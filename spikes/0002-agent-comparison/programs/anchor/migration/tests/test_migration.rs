//! Tests of the built program in LiteSVM. Run `./build` first.
use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{instruction::Instruction, program_pack::Pack, system_program},
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    anchor_spl::{
        associated_token::{
            get_associated_token_address, spl_associated_token_account::instruction as ata,
        },
        token::spl_token::{self, instruction as spl},
    },
    litesvm::LiteSVM,
    migration::state::Migration,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const NOW: i64 = 1_000;
const ENDS_AT: i64 = 2_000;
const ID: u64 = 7;
const FILL: u64 = 1_000_000;

/// A chain with two mints, a migration that is not started yet, its admin and a holder.
struct World {
    svm: LiteSVM,
    admin: Keypair,
    holder: Keypair,
    stranger: Keypair,
    old_mint: Pubkey,
    new_mint: Pubkey,
    migration: Pubkey,
    vault: Pubkey,
    holder_old: Pubkey,
    holder_new: Pubkey,
    admin_new: Pubkey,
}

type Outcome = std::result::Result<(), String>;

impl World {
    fn new() -> Self {
        let mut svm: LiteSVM = LiteSVM::new();
        let bytes = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/migration.so"
        ));
        svm.add_program(migration::id(), bytes).unwrap();

        let [admin, holder, stranger] = [Keypair::new(), Keypair::new(), Keypair::new()];
        for person in [&admin, &holder, &stranger] {
            svm.airdrop(&person.pubkey(), 10_000_000_000).unwrap();
        }

        let migration: Pubkey = migration_address(&admin.pubkey(), ID);
        let mut world = World {
            svm,
            admin,
            holder,
            stranger,
            old_mint: Pubkey::default(),
            new_mint: Pubkey::default(),
            migration,
            vault: Pubkey::default(),
            holder_old: Pubkey::default(),
            holder_new: Pubkey::default(),
            admin_new: Pubkey::default(),
        };
        world.set_time(NOW);
        world.old_mint = world.create_mint();
        world.new_mint = world.create_mint();
        world.vault = get_associated_token_address(&migration, &world.new_mint);

        let (holder, admin) = (world.holder.pubkey(), world.admin.pubkey());
        world.holder_old = world.create_token_account(world.old_mint, holder);
        world.holder_new = world.create_token_account(world.new_mint, holder);
        world.admin_new = world.create_token_account(world.new_mint, admin);
        world
    }

    /// A world with a started, filled migration and a holder of `old_amount` old tokens.
    fn started(numerator: u64, denominator: u64, fill: u64, old_amount: u64) -> Self {
        let mut world = World::new();
        world.start(numerator, denominator, ENDS_AT).unwrap();
        world.mint_to(world.new_mint, world.vault, fill);
        world.mint_to(world.old_mint, world.holder_old, old_amount);
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    fn send(&mut self, instructions: &[Instruction], signers: &[&Keypair]) -> Outcome {
        self.svm.expire_blockhash();
        let payer: Pubkey = signers[0].pubkey();
        let message =
            Message::new_with_blockhash(instructions, Some(&payer), &self.svm.latest_blockhash());
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), signers).unwrap();
        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!("{:?} {:?}", failure.err, failure.meta.logs)),
        }
    }

    /// The admin is the mint and freeze authority of every mint.
    fn create_mint(&mut self) -> Pubkey {
        let mint = Keypair::new();
        let admin = self.admin.insecure_clone();
        let key: Pubkey = mint.pubkey();
        let create = self.create_account(&key, spl_token::state::Mint::LEN);
        let initialize =
            spl::initialize_mint2(&spl_token::ID, &key, &admin.pubkey(), Some(&admin.pubkey()), 6)
                .unwrap();
        self.send(&[create, initialize], &[&admin, &mint]).unwrap();
        key
    }

    /// A token account that is not an associated one.
    fn create_token_account(&mut self, mint: Pubkey, owner: Pubkey) -> Pubkey {
        let account = Keypair::new();
        let admin = self.admin.insecure_clone();
        let key: Pubkey = account.pubkey();
        let create = self.create_account(&key, spl_token::state::Account::LEN);
        let initialize = spl::initialize_account3(&spl_token::ID, &key, &mint, &owner).unwrap();
        self.send(&[create, initialize], &[&admin, &account]).unwrap();
        key
    }

    fn create_account(&self, key: &Pubkey, space: usize) -> Instruction {
        anchor_lang::solana_program::system_instruction::create_account(
            &self.admin.pubkey(),
            key,
            self.svm.minimum_balance_for_rent_exemption(space),
            space as u64,
            &spl_token::ID,
        )
    }

    fn mint_to(&mut self, mint: Pubkey, account: Pubkey, amount: u64) {
        let admin = self.admin.insecure_clone();
        let instruction =
            spl::mint_to(&spl_token::ID, &mint, &account, &admin.pubkey(), &[], amount).unwrap();
        self.send(&[instruction], &[&admin]).unwrap();
    }

    fn balance(&self, account: Pubkey) -> u64 {
        let data = self.svm.get_account(&account).unwrap().data;
        spl_token::state::Account::unpack(&data).unwrap().amount
    }

    fn supply(&self, mint: Pubkey) -> u64 {
        let data = self.svm.get_account(&mint).unwrap().data;
        spl_token::state::Mint::unpack(&data).unwrap().supply
    }

    fn state(&self) -> Migration {
        let data = self.svm.get_account(&self.migration).unwrap().data;
        Migration::try_deserialize(&mut data.as_slice()).unwrap()
    }

    fn lamports(&self, account: &Pubkey) -> u64 {
        self.svm.get_balance(account).unwrap_or(0)
    }

    fn start_accounts(&self) -> migration::accounts::Start {
        migration::accounts::Start {
            admin: self.admin.pubkey(),
            old_mint: self.old_mint,
            new_mint: self.new_mint,
            migration: self.migration,
            vault: self.vault,
            token_program: spl_token::ID,
            associated_token_program: anchor_spl::associated_token::ID,
            system_program: system_program::ID,
        }
    }

    fn swap_accounts(&self) -> migration::accounts::Swap {
        migration::accounts::Swap {
            holder: self.holder.pubkey(),
            migration: self.migration,
            old_mint: self.old_mint,
            holder_old: self.holder_old,
            holder_new: self.holder_new,
            vault: self.vault,
            token_program: spl_token::ID,
        }
    }

    fn finish_accounts(&self) -> migration::accounts::Finish {
        migration::accounts::Finish {
            admin: self.admin.pubkey(),
            migration: self.migration,
            admin_new: self.admin_new,
            vault: self.vault,
            token_program: spl_token::ID,
        }
    }

    fn start(&mut self, numerator: u64, denominator: u64, ends_at: i64) -> Outcome {
        self.start_with(self.start_accounts(), numerator, denominator, ends_at)
    }

    fn start_with(
        &mut self,
        accounts: migration::accounts::Start,
        numerator: u64,
        denominator: u64,
        ends_at: i64,
    ) -> Outcome {
        let data = migration::instruction::Start { id: ID, numerator, denominator, ends_at };
        let admin = self.admin.insecure_clone();
        self.send(&[instruction(accounts, data)], &[&admin])
    }

    fn swap(&mut self, amount: u64) -> Outcome {
        self.swap_with(self.swap_accounts(), amount)
    }

    fn swap_with(&mut self, accounts: migration::accounts::Swap, amount: u64) -> Outcome {
        let holder = self.holder.insecure_clone();
        let data = migration::instruction::Swap { amount };
        self.send(&[instruction(accounts, data)], &[&holder])
    }

    fn set_paused(&mut self, admin: &Keypair, paused: bool) -> Outcome {
        let accounts = migration::accounts::SetPaused {
            admin: admin.pubkey(),
            migration: self.migration,
        };
        let data = migration::instruction::SetPaused { paused };
        self.send(&[instruction(accounts, data)], &[admin])
    }

    fn finish(&mut self) -> Outcome {
        let admin = self.admin.insecure_clone();
        self.finish_with(self.finish_accounts(), &admin)
    }

    fn finish_with(&mut self, accounts: migration::accounts::Finish, admin: &Keypair) -> Outcome {
        self.send(&[instruction(accounts, migration::instruction::Finish {})], &[admin])
    }
}

fn migration_address(admin: &Pubkey, id: u64) -> Pubkey {
    let seeds: &[&[u8]] = &[b"migration", admin.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(seeds, &migration::id()).0
}

fn instruction(accounts: impl ToAccountMetas, data: impl InstructionData) -> Instruction {
    Instruction::new_with_bytes(migration::id(), &data.data(), accounts.to_account_metas(None))
}

/// The instruction failed for the expected reason, not for another one.
#[track_caller]
fn assert_fails(outcome: Outcome, reason: &str) {
    let message: String = outcome.expect_err("must fail");
    assert!(message.contains(reason), "expected {reason}, got {message}");
}

#[test]
fn start_stores_the_terms() {
    let mut world = World::new();
    world.start(3, 2, NOW + 1).unwrap();

    let state: Migration = world.state();
    assert_eq!(state.admin, world.admin.pubkey());
    assert_eq!(state.id, ID);
    assert_eq!(state.old_mint, world.old_mint);
    assert_eq!(state.new_mint, world.new_mint);
    assert_eq!((state.numerator, state.denominator), (3, 2));
    assert_eq!(state.ends_at, NOW + 1);
    assert!(!state.paused);
    assert_eq!(world.balance(world.vault), 0);

    assert_fails(world.start(1, 1, ENDS_AT), "already in use");
}

#[test]
fn start_refuses_bad_terms() {
    let mut world = World::new();
    assert_fails(world.start(0, 1, ENDS_AT), "ZeroRatio");
    assert_fails(world.start(1, 0, ENDS_AT), "ZeroRatio");
    assert_fails(world.start(1, 1, NOW), "EndNotInFuture");
    assert_fails(world.start(1, 1, i64::MIN), "EndNotInFuture");

    let mut accounts = world.start_accounts();
    accounts.old_mint = world.new_mint;
    assert_fails(world.start_with(accounts, 1, 1, ENDS_AT), "SameMint");

    let mut accounts = world.start_accounts();
    accounts.vault = world.admin_new;
    assert!(world.start_with(accounts, 1, 1, ENDS_AT).is_err());
}

#[test]
fn nobody_can_block_start_in_advance() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    let create = ata::create_associated_token_account(
        &stranger.pubkey(),
        &world.migration,
        &world.new_mint,
        &spl_token::ID,
    );
    let gift = anchor_lang::solana_program::system_instruction::transfer(
        &stranger.pubkey(),
        &world.migration,
        5_000_000,
    );
    world.send(&[create, gift], &[&stranger]).unwrap();
    world.mint_to(world.new_mint, world.vault, 5);

    world.start(1, 1, ENDS_AT).unwrap();
    world.mint_to(world.old_mint, world.holder_old, 5);
    world.swap(5).unwrap();
    assert_eq!(world.balance(world.holder_new), 5);
}

#[test]
fn swap_burns_and_pays_rounded_down() {
    let mut world = World::started(2, 3, FILL, 1_000);
    world.swap(100).unwrap();

    assert_eq!(world.balance(world.holder_old), 900);
    assert_eq!(world.supply(world.old_mint), 900);
    assert_eq!(world.balance(world.holder_new), 66);
    assert_eq!(world.balance(world.vault), FILL - 66);

    assert_fails(world.swap(1), "ZeroPayout");
    assert_fails(world.swap(0), "ZeroPayout");
    assert_fails(world.swap(901), "insufficient funds");
    assert_eq!(world.balance(world.holder_old), 900);
}

#[test]
fn swap_handles_the_whole_range() {
    let mut world = World::started(u64::MAX, u64::MAX, u64::MAX, u64::MAX);
    world.swap(u64::MAX).unwrap();
    assert_eq!(world.balance(world.holder_new), u64::MAX);
    assert_eq!(world.supply(world.old_mint), 0);

    let mut world = World::started(u64::MAX, 2, u64::MAX, u64::MAX);
    assert_fails(world.swap(3), "PayoutOverflow");
    assert_fails(world.swap(u64::MAX), "PayoutOverflow");
    world.swap(2).unwrap();
    assert_eq!(world.balance(world.holder_new), u64::MAX);
}

#[test]
fn swap_fails_as_a_whole_if_the_vault_is_too_empty() {
    let mut world = World::started(1, 1, 10, 100);
    assert_fails(world.swap(11), "insufficient funds");
    assert_eq!(world.balance(world.holder_old), 100);
    world.swap(10).unwrap();
}

#[test]
fn swap_ends_exactly_at_the_end() {
    let mut world = World::started(1, 1, FILL, 100);
    world.set_time(ENDS_AT - 1);
    world.swap(1).unwrap();
    world.set_time(ENDS_AT);
    assert_fails(world.swap(1), "Ended");
}

#[test]
fn only_the_admin_pauses() {
    let mut world = World::started(1, 1, FILL, 100);
    let admin = world.admin.insecure_clone();
    let stranger = world.stranger.insecure_clone();

    assert_fails(world.set_paused(&stranger, true), "ConstraintSeeds");
    world.set_paused(&admin, true).unwrap();
    assert!(world.state().paused);
    assert_fails(world.swap(1), "Paused");
    assert_fails(world.set_paused(&stranger, false), "ConstraintSeeds");
    world.set_paused(&admin, false).unwrap();
    world.swap(1).unwrap();
}

#[test]
fn swap_refuses_foreign_accounts() {
    let mut world = World::started(1, 1, FILL, 100);
    let stranger: Pubkey = world.stranger.pubkey();
    let worthless: Pubkey = world.create_mint();
    let holder: Pubkey = world.holder.pubkey();
    let worthless_account: Pubkey = world.create_token_account(worthless, holder);
    world.mint_to(worthless, worthless_account, 100);

    let mut accounts = world.swap_accounts();
    accounts.old_mint = worthless;
    accounts.holder_old = worthless_account;
    assert_fails(world.swap_with(accounts, 1), "ConstraintHasOne");

    let mut accounts = world.swap_accounts();
    accounts.holder_old = worthless_account;
    assert_fails(world.swap_with(accounts, 1), "ConstraintTokenMint");

    let mut accounts = world.swap_accounts();
    accounts.holder_new = worthless_account;
    assert_fails(world.swap_with(accounts, 1), "ConstraintTokenMint");

    let mut accounts = world.swap_accounts();
    accounts.holder_new = world.vault;
    assert!(world.swap_with(accounts, 1).is_err());

    // Another account of the migration for the new token is not its vault.
    let second: Pubkey = world.create_token_account(world.new_mint, world.migration);
    world.mint_to(world.new_mint, second, 100);
    let mut accounts = world.swap_accounts();
    accounts.vault = second;
    assert_fails(world.swap_with(accounts, 1), "ConstraintAddress");

    // Old tokens of somebody else.
    let foreign: Pubkey = world.create_token_account(world.old_mint, stranger);
    world.mint_to(world.old_mint, foreign, 100);
    let mut accounts = world.swap_accounts();
    accounts.holder_old = foreign;
    assert_fails(world.swap_with(accounts, 1), "ConstraintTokenOwner");

    let mut accounts = world.swap_accounts();
    accounts.token_program = system_program::ID;
    assert_fails(world.swap_with(accounts, 1), "InvalidProgramId");
}

#[test]
fn swap_needs_the_signature_of_the_holder() {
    let mut world = World::started(1, 1, FILL, 100);
    let data = migration::instruction::Swap { amount: 1 };
    let mut unsigned: Instruction = instruction(world.swap_accounts(), data);
    let holder: Pubkey = world.holder.pubkey();
    for meta in unsigned.accounts.iter_mut().filter(|meta| meta.pubkey == holder) {
        meta.is_signer = false;
    }
    let stranger = world.stranger.insecure_clone();
    assert_fails(world.send(&[unsigned], &[&stranger]), "AccountNotSigner");
}

#[test]
fn finish_returns_everything_and_closes() {
    let mut world = World::started(1, 1, FILL, 100);
    world.swap(100).unwrap();
    let admin = world.admin.insecure_clone();
    world.set_paused(&admin, true).unwrap();

    world.set_time(ENDS_AT - 1);
    assert_fails(world.finish(), "NotEnded");
    world.set_time(ENDS_AT);

    let storage: u64 = world.lamports(&world.migration) + world.lamports(&world.vault);
    let before: u64 = world.lamports(&admin.pubkey());
    world.finish().unwrap();
    let fee: u64 = 5_000;
    assert_eq!(world.lamports(&admin.pubkey()), before + storage - fee);
    assert_eq!(world.balance(world.admin_new), FILL - 100);
    assert_eq!(world.lamports(&world.migration), 0);
    assert_eq!(world.lamports(&world.vault), 0);

    assert!(world.finish().is_err());
    assert!(world.swap(1).is_err());

    // The same id can be used again.
    world.start(5, 1, ENDS_AT + 10).unwrap();
    assert_eq!(world.state().numerator, 5);
}

#[test]
fn finish_closes_an_empty_frozen_vault() {
    let mut world = World::started(1, 1, 0, 0);
    let admin = world.admin.insecure_clone();
    let freeze = spl::freeze_account(
        &spl_token::ID,
        &world.vault,
        &world.new_mint,
        &admin.pubkey(),
        &[],
    )
    .unwrap();
    world.send(&[freeze], &[&admin]).unwrap();
    world.set_time(ENDS_AT);
    world.finish().unwrap();
    assert_eq!(world.lamports(&world.vault), 0);
}

#[test]
fn only_the_admin_finishes_and_only_to_the_own_account() {
    let mut world = World::started(1, 1, FILL, 0);
    world.set_time(ENDS_AT);
    let stranger = world.stranger.insecure_clone();
    let admin = world.admin.insecure_clone();
    let stranger_new: Pubkey = world.create_token_account(world.new_mint, stranger.pubkey());

    let mut accounts = world.finish_accounts();
    accounts.admin = stranger.pubkey();
    accounts.admin_new = stranger_new;
    assert_fails(world.finish_with(accounts, &stranger), "ConstraintSeeds");

    let mut accounts = world.finish_accounts();
    accounts.admin_new = stranger_new;
    assert_fails(world.finish_with(accounts, &admin), "ConstraintTokenOwner");

    let mut accounts = world.finish_accounts();
    accounts.admin_new = world.vault;
    assert!(world.finish_with(accounts, &admin).is_err());

    // Closing with another account in place of the vault would strand the real one.
    let second: Pubkey = world.create_token_account(world.new_mint, world.migration);
    let mut accounts = world.finish_accounts();
    accounts.vault = second;
    assert_fails(world.finish_with(accounts, &admin), "ConstraintAddress");

    assert_eq!(world.balance(world.vault), FILL);
}
