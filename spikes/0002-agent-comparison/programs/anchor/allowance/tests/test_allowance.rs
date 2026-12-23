//! Runs the built program (`./build` first) in LiteSVM.

use {
    allowance::{accounts, instruction, Spender, Treasury},
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{instruction::Instruction, program_pack::Pack, system_program},
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    anchor_spl::{
        associated_token::{get_associated_token_address, ID as ASSOCIATED_TOKEN_ID},
        token::{spl_token, ID as TOKEN_ID},
    },
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const DAY: i64 = 86_400;
const START: i64 = 20_000 * DAY + 100;
const FUNDS: u64 = 1_000_000;

struct World {
    svm: LiteSVM,
    owner: Keypair,
    spender: Keypair,
    stranger: Keypair,
    mint: Pubkey,
    treasury: Pubkey,
    vault: Pubkey,
}

/// Account of the same program or token program as the real one, made by hand.
fn put_account(svm: &mut LiteSVM, address: Pubkey, owner: Pubkey, data: Vec<u8>) {
    let mut account = svm.get_account(&svm.airdrop_pubkey()).unwrap();
    account.lamports = svm.minimum_balance_for_rent_exemption(data.len());
    account.data = data;
    account.owner = owner;
    svm.set_account(address, account).unwrap();
}

fn put_mint(svm: &mut LiteSVM) -> Pubkey {
    let mint: Pubkey = Pubkey::new_unique();
    let state = spl_token::state::Mint {
        supply: FUNDS * 10,
        decimals: 6,
        is_initialized: true,
        ..Default::default()
    };
    let mut data: Vec<u8> = vec![0; spl_token::state::Mint::LEN];
    state.pack_into_slice(&mut data);
    put_account(svm, mint, TOKEN_ID, data);
    mint
}

fn put_tokens_at(svm: &mut LiteSVM, address: Pubkey, mint: Pubkey, owner: Pubkey, amount: u64) {
    let state = spl_token::state::Account {
        mint,
        owner,
        amount,
        state: spl_token::state::AccountState::Initialized,
        ..Default::default()
    };
    let mut data: Vec<u8> = vec![0; spl_token::state::Account::LEN];
    state.pack_into_slice(&mut data);
    put_account(svm, address, TOKEN_ID, data);
}

/// Token account that is not an associated one.
fn put_tokens(svm: &mut LiteSVM, mint: Pubkey, owner: Pubkey, amount: u64) -> Pubkey {
    let address: Pubkey = Pubkey::new_unique();
    put_tokens_at(svm, address, mint, owner, amount);
    address
}

fn send(svm: &mut LiteSVM, signer: &Keypair, instruction: Instruction) -> Result<(), String> {
    svm.expire_blockhash();
    let message = Message::new_with_blockhash(
        &[instruction],
        Some(&signer.pubkey()),
        &svm.latest_blockhash(),
    );
    let transaction =
        VersionedTransaction::try_new(VersionedMessage::Legacy(message), &[signer]).unwrap();

    match svm.send_transaction(transaction) {
        Ok(_) => Ok(()),
        Err(failure) => Err(format!("{:?} {:?}", failure.err, failure.meta.logs)),
    }
}

fn expect_error(result: Result<(), String>, text: &str) {
    let error: String = result.expect_err("has to fail");
    assert!(error.contains(text), "expected {text}: {error}");
}

fn treasury_address(owner: &Pubkey, id: u64) -> Pubkey {
    let seeds: [&[u8]; 3] = [b"treasury", owner.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(&seeds, &allowance::ID).0
}

fn permission_address(treasury: &Pubkey, spender: &Pubkey) -> Pubkey {
    let seeds: [&[u8]; 3] = [b"spender", treasury.as_ref(), spender.as_ref()];
    Pubkey::find_program_address(&seeds, &allowance::ID).0
}

fn create_instruction(owner: Pubkey, mint: Pubkey, id: u64) -> Instruction {
    let treasury: Pubkey = treasury_address(&owner, id);
    Instruction::new_with_bytes(
        allowance::ID,
        &instruction::CreateTreasury { id }.data(),
        accounts::CreateTreasury {
            owner,
            mint,
            treasury,
            vault: get_associated_token_address(&treasury, &mint),
            token_program: TOKEN_ID,
            associated_token_program: ASSOCIATED_TOKEN_ID,
            system_program: system_program::ID,
        }
        .to_account_metas(None),
    )
}

impl World {
    /// A funded treasury without spenders.
    fn new() -> World {
        let mut svm = LiteSVM::new();
        let program = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/allowance.so"
        ));
        svm.add_program(allowance::ID, program).unwrap();

        let owner = Keypair::new();
        let spender = Keypair::new();
        let stranger = Keypair::new();
        for person in [&owner, &spender, &stranger] {
            svm.airdrop(&person.pubkey(), 10_000_000_000).unwrap();
        }

        let mint: Pubkey = put_mint(&mut svm);
        let treasury: Pubkey = treasury_address(&owner.pubkey(), 7);
        let vault: Pubkey = get_associated_token_address(&treasury, &mint);
        let mut world = World {
            svm,
            owner,
            spender,
            stranger,
            mint,
            treasury,
            vault,
        };
        world.set_time(START);

        let create: Instruction = create_instruction(world.owner.pubkey(), mint, 7);
        send(&mut world.svm, &world.owner, create).unwrap();

        let source: Pubkey = put_tokens(&mut world.svm, mint, world.stranger.pubkey(), FUNDS);
        let fill = spl_token::instruction::transfer(
            &TOKEN_ID,
            &source,
            &vault,
            &world.stranger.pubkey(),
            &[],
            FUNDS,
        )
        .unwrap();
        send(&mut world.svm, &world.stranger, fill).unwrap();
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    fn permission(&self) -> Pubkey {
        permission_address(&self.treasury, &self.spender.pubkey())
    }

    fn permission_state(&self) -> Spender {
        let account = self.svm.get_account(&self.permission()).unwrap();
        Spender::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    fn tokens(&self, address: Pubkey) -> u64 {
        let account = self.svm.get_account(&address).unwrap();
        spl_token::state::Account::unpack(&account.data).unwrap().amount
    }

    fn new_tokens(&mut self, owner: Pubkey) -> Pubkey {
        put_tokens(&mut self.svm, self.mint, owner, 0)
    }

    fn set_for(&self, owner: Pubkey, spender: Pubkey, daily_limit: u64) -> Instruction {
        Instruction::new_with_bytes(
            allowance::ID,
            &instruction::SetSpender { daily_limit }.data(),
            accounts::SetSpender {
                owner,
                spender,
                treasury: self.treasury,
                permission: permission_address(&self.treasury, &spender),
                system_program: system_program::ID,
            }
            .to_account_metas(None),
        )
    }

    fn remove_for(&self, owner: Pubkey, spender: Pubkey) -> Instruction {
        Instruction::new_with_bytes(
            allowance::ID,
            &instruction::RemoveSpender {}.data(),
            accounts::RemoveSpender {
                owner,
                spender,
                treasury: self.treasury,
                permission: permission_address(&self.treasury, &spender),
            }
            .to_account_metas(None),
        )
    }

    fn spend_accounts(&self, recipient_tokens: Pubkey) -> accounts::Spend {
        accounts::Spend {
            spender: self.spender.pubkey(),
            treasury: self.treasury,
            permission: self.permission(),
            vault: self.vault,
            recipient_tokens,
            token_program: TOKEN_ID,
        }
    }

    fn spend_with(&mut self, accounts: accounts::Spend, amount: u64) -> Result<(), String> {
        let instruction = Instruction::new_with_bytes(
            allowance::ID,
            &instruction::Spend { amount }.data(),
            accounts.to_account_metas(None),
        );
        let signer: Keypair = if accounts.spender == self.stranger.pubkey() {
            self.stranger.insecure_clone()
        } else {
            self.spender.insecure_clone()
        };
        send(&mut self.svm, &signer, instruction)
    }

    fn spend(&mut self, recipient_tokens: Pubkey, amount: u64) -> Result<(), String> {
        let accounts: accounts::Spend = self.spend_accounts(recipient_tokens);
        self.spend_with(accounts, amount)
    }

    fn set(&mut self, daily_limit: u64) {
        let set = self.set_for(self.owner.pubkey(), self.spender.pubkey(), daily_limit);
        send(&mut self.svm, &self.owner, set).unwrap();
    }

    fn remove(&mut self) {
        let remove = self.remove_for(self.owner.pubkey(), self.spender.pubkey());
        send(&mut self.svm, &self.owner, remove).unwrap();
    }

    fn withdraw(&mut self, signer: &Keypair, to: Pubkey, amount: u64) -> Result<(), String> {
        let instruction = Instruction::new_with_bytes(
            allowance::ID,
            &instruction::Withdraw { amount }.data(),
            accounts::Withdraw {
                owner: signer.pubkey(),
                treasury: self.treasury,
                vault: self.vault,
                owner_tokens: to,
                token_program: TOKEN_ID,
            }
            .to_account_metas(None),
        );
        send(&mut self.svm, signer, instruction)
    }
}

#[test]
fn creates_the_treasury_once() {
    let mut world = World::new();
    let account = world.svm.get_account(&world.treasury).unwrap();
    let treasury = Treasury::try_deserialize(&mut account.data.as_slice()).unwrap();
    assert_eq!(treasury.owner, world.owner.pubkey());
    assert_eq!(treasury.id, 7);
    assert_eq!(treasury.mint, world.mint);
    assert_eq!(world.tokens(world.vault), FUNDS);

    let again = create_instruction(world.owner.pubkey(), world.mint, 7);
    expect_error(send(&mut world.svm, &world.owner, again), "already in use");
}

#[test]
fn accounts_made_in_advance_do_not_block() {
    let mut world = World::new();
    let owner: Pubkey = world.owner.pubkey();
    let treasury: Pubkey = treasury_address(&owner, 8);
    let vault: Pubkey = get_associated_token_address(&treasury, &world.mint);
    put_tokens_at(&mut world.svm, vault, world.mint, treasury, 5);
    world.svm.airdrop(&treasury, 1_000_000).unwrap();
    world.svm.airdrop(&world.permission(), 1_000_000).unwrap();

    let create = create_instruction(owner, world.mint, 8);
    send(&mut world.svm, &world.owner, create).unwrap();
    assert_eq!(world.tokens(vault), 5);
    world.set(10);
    assert_eq!(world.permission_state().daily_limit, 10);
}

#[test]
fn daily_limit_holds_over_several_payments_and_days() {
    let mut world = World::new();
    let shop: Pubkey = world.new_tokens(Pubkey::new_unique());
    world.set(100);

    expect_error(world.spend(shop, 0), "ZeroAmount");
    expect_error(world.spend(shop, 101), "DailyLimitExceeded");
    world.spend(shop, 60).unwrap();
    expect_error(world.spend(shop, 41), "DailyLimitExceeded");
    expect_error(world.spend(shop, u64::MAX), "DailyLimitExceeded");
    world.spend(shop, 40).unwrap();

    world.set_time(20_001 * DAY - 1);
    expect_error(world.spend(shop, 1), "DailyLimitExceeded");
    world.set_time(20_001 * DAY);
    world.spend(shop, 100).unwrap();
    expect_error(world.spend(shop, 1), "DailyLimitExceeded");

    assert_eq!(world.tokens(shop), 200);
    assert_eq!(world.tokens(world.vault), FUNDS - 200);
    let state: Spender = world.permission_state();
    assert_eq!(state.treasury, world.treasury);
    assert_eq!(state.spender, world.spender.pubkey());
    assert_eq!((state.daily_limit, state.day, state.spent), (100, 20_001, 100));
}

#[test]
fn a_new_limit_keeps_what_was_spent() {
    let mut world = World::new();
    let shop: Pubkey = world.new_tokens(Pubkey::new_unique());
    world.set(100);
    world.spend(shop, 80).unwrap();

    world.set(50);
    expect_error(world.spend(shop, 1), "DailyLimitExceeded");
    world.set(90);
    expect_error(world.spend(shop, 11), "DailyLimitExceeded");
    world.spend(shop, 10).unwrap();

    world.set(u64::MAX);
    expect_error(world.spend(shop, u64::MAX), "DailyLimitExceeded");
    expect_error(world.spend(shop, FUNDS), "insufficient funds");
    assert_eq!(world.permission_state().spent, 90);
}

#[test]
fn removal_closes_and_pays_the_owner() {
    let mut world = World::new();
    let shop: Pubkey = world.new_tokens(Pubkey::new_unique());
    world.set(100);
    world.spend(shop, 30).unwrap();

    let storage: u64 = world.svm.get_balance(&world.permission()).unwrap();
    let before: u64 = world.svm.get_balance(&world.owner.pubkey()).unwrap();
    world.remove();
    let after: u64 = world.svm.get_balance(&world.owner.pubkey()).unwrap();

    let fee: u64 = 5_000;
    assert_eq!(after, before + storage - fee);
    assert_eq!(world.svm.get_balance(&world.permission()).unwrap_or(0), 0);
    expect_error(world.spend(shop, 1), "AccountNotInitialized");
}

#[test]
fn removing_and_adding_again_does_not_reset_the_day() {
    let mut world = World::new();
    let shop: Pubkey = world.new_tokens(Pubkey::new_unique());
    world.set(100);
    world.spend(shop, 70).unwrap();

    world.remove();
    world.set(100);
    assert_eq!(world.permission_state().spent, 70);
    expect_error(world.spend(shop, 31), "DailyLimitExceeded");
    world.spend(shop, 30).unwrap();

    world.remove();
    world.set(100);
    expect_error(world.spend(shop, 1), "DailyLimitExceeded");

    world.remove();
    world.set_time(START + DAY);
    world.set(100);
    world.spend(shop, 100).unwrap();
}

#[test]
fn many_removed_spenders_are_remembered() {
    let mut world = World::new();
    let shop: Pubkey = world.new_tokens(Pubkey::new_unique());
    let mut spenders: Vec<Keypair> = Vec::new();

    for _ in 0..40 {
        let spender = Keypair::new();
        world.svm.airdrop(&spender.pubkey(), 1_000_000_000).unwrap();
        world.spender = spender.insecure_clone();
        world.set(10);
        world.spend(shop, 9).unwrap();
        world.remove();
        spenders.push(spender);
    }

    let account = world.svm.get_account(&world.treasury).unwrap();
    assert_eq!(account.data.len(), Treasury::FIELDS_SIZE + 40 * 48);
    assert_eq!(
        account.lamports,
        world.svm.minimum_balance_for_rent_exemption(account.data.len())
    );

    for spender in &spenders {
        world.spender = spender.insecure_clone();
        world.set(10);
        expect_error(world.spend(shop, 2), "DailyLimitExceeded");
        world.spend(shop, 1).unwrap();
    }

    // The next day the records are reused.
    world.set_time(START + DAY);
    world.spend(shop, 10).unwrap();
    world.remove();
    let size: usize = world.svm.get_account(&world.treasury).unwrap().data.len();
    assert_eq!(size, account.data.len());

    let owner = world.owner.insecure_clone();
    let purse: Pubkey = world.new_tokens(owner.pubkey());
    world.withdraw(&owner, purse, 1).unwrap();
}

#[test]
fn only_the_owner_manages() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    let owner = world.owner.insecure_clone();
    world.set(100);

    let set = world.set_for(stranger.pubkey(), stranger.pubkey(), 100);
    expect_error(send(&mut world.svm, &stranger, set), "NotTheOwner");
    let remove = world.remove_for(stranger.pubkey(), world.spender.pubkey());
    expect_error(send(&mut world.svm, &stranger, remove), "NotTheOwner");

    // The owner is named, but does not sign.
    let mut set = world.set_for(owner.pubkey(), stranger.pubkey(), 100);
    set.accounts[0].is_signer = false;
    expect_error(send(&mut world.svm, &stranger, set), "AccountNotSigner");
    let mut remove = world.remove_for(owner.pubkey(), world.spender.pubkey());
    remove.accounts[0].is_signer = false;
    expect_error(send(&mut world.svm, &stranger, remove), "AccountNotSigner");

    let loot: Pubkey = world.new_tokens(stranger.pubkey());
    expect_error(world.withdraw(&stranger, loot, 1), "NotTheOwner");
    expect_error(world.withdraw(&owner, loot, 1), "ConstraintTokenOwner");

    let purse: Pubkey = world.new_tokens(owner.pubkey());
    expect_error(world.withdraw(&owner, purse, FUNDS + 1), "insufficient funds");
    world.withdraw(&owner, purse, FUNDS).unwrap();
    assert_eq!(world.tokens(purse), FUNDS);
}

#[test]
fn spending_refuses_wrong_accounts() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    let shop: Pubkey = world.new_tokens(stranger.pubkey());
    world.set(100);

    // Somebody else with the permission of the spender.
    let mut accounts = world.spend_accounts(shop);
    accounts.spender = stranger.pubkey();
    expect_error(world.spend_with(accounts, 1), "ConstraintSeeds");

    // A permission of the stranger's own treasury.
    let create = create_instruction(stranger.pubkey(), world.mint, 7);
    send(&mut world.svm, &stranger, create).unwrap();
    let own_treasury: Pubkey = treasury_address(&stranger.pubkey(), 7);
    let own_permission: Pubkey = permission_address(&own_treasury, &stranger.pubkey());
    let mut set = world.set_for(stranger.pubkey(), stranger.pubkey(), 100);
    set.accounts[2].pubkey = own_treasury;
    set.accounts[3].pubkey = own_permission;
    send(&mut world.svm, &stranger, set).unwrap();

    let mut accounts = world.spend_accounts(shop);
    accounts.spender = stranger.pubkey();
    accounts.permission = own_permission;
    expect_error(world.spend_with(accounts, 1), "ConstraintSeeds");

    let mut accounts = world.spend_accounts(shop);
    accounts.spender = stranger.pubkey();
    accounts.permission = own_permission;
    accounts.treasury = own_treasury;
    expect_error(world.spend_with(accounts, 1), "ConstraintTokenOwner");

    // Another token account of the treasury, another mint, the vault itself, a false program.
    let mut accounts = world.spend_accounts(shop);
    accounts.vault = put_tokens(&mut world.svm, world.mint, world.treasury, 50);
    expect_error(world.spend_with(accounts, 1), "ConstraintAssociated");

    let other_mint: Pubkey = put_mint(&mut world.svm);
    let other: Pubkey = put_tokens(&mut world.svm, other_mint, stranger.pubkey(), 0);
    expect_error(world.spend(other, 1), "ConstraintTokenMint");
    assert!(world.spend(world.vault, 1).is_err());

    let mut accounts = world.spend_accounts(shop);
    accounts.token_program = system_program::ID;
    expect_error(world.spend_with(accounts, 1), "InvalidProgramId");

    assert_eq!(world.permission_state().spent, 0);
    assert_eq!(world.tokens(world.vault), FUNDS);
}
