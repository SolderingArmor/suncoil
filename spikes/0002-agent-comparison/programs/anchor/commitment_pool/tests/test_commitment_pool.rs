//! Runs the built program in LiteSVM: the rules of the specification, misuse, and a random
//! comparison with a model. Build first: the tests load `target/deploy/commitment_pool.so`.
use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{
            instruction::{AccountMeta, Instruction},
            program_pack::Pack,
            system_instruction, system_program,
        },
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    anchor_spl::{
        associated_token::{self, get_associated_token_address},
        token::spl_token,
    },
    commitment_pool::{accounts, instruction, Member, Pool},
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const START: i64 = 1_800_000_000;
const END: i64 = START + 1_000;
const SOL: u64 = 1_000_000_000;

/// A person with SOL and a token account that is not the associated one.
struct Person {
    keypair: Keypair,
    tokens: Pubkey,
}

impl Person {
    fn key(&self) -> Pubkey {
        self.keypair.pubkey()
    }
}

/// A chain with one mint; `creator` is its authority.
struct World {
    svm: LiteSVM,
    creator: Keypair,
    mint: Pubkey,
    pool: Pubkey,
}

fn pool_address(creator: &Pubkey, id: u64) -> Pubkey {
    let seeds: &[&[u8]] = &[b"pool", creator.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(seeds, &commitment_pool::ID).0
}

fn member_address(pool: &Pubkey, owner: &Pubkey) -> Pubkey {
    let seeds: &[&[u8]] = &[b"member", pool.as_ref(), owner.as_ref()];
    Pubkey::find_program_address(seeds, &commitment_pool::ID).0
}

impl World {
    /// A chain without a pool; `pool` is the address of the one with id 7.
    fn without_pool() -> World {
        let mut svm: LiteSVM = LiteSVM::new();
        let program: &[u8] = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/commitment_pool.so"
        ));
        svm.add_program(commitment_pool::ID, program).unwrap();
        let creator: Keypair = Keypair::new();
        svm.airdrop(&creator.pubkey(), 1_000 * SOL).unwrap();
        let pool: Pubkey = pool_address(&creator.pubkey(), 7);
        let mut world: World = World {
            svm,
            creator,
            mint: Pubkey::default(),
            pool,
        };
        world.set_time(START);
        world.mint = world.new_mint();
        world
    }

    fn new() -> World {
        let mut world: World = World::without_pool();
        let create: Instruction = world.create_pool(7, END);
        world.send_as_creator(&[create]).unwrap();
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    fn send(&mut self, instructions: &[Instruction], signers: &[&Keypair]) -> Result<(), String> {
        self.svm.expire_blockhash();
        let message: Message = Message::new_with_blockhash(
            instructions,
            Some(&signers[0].pubkey()),
            &self.svm.latest_blockhash(),
        );
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), signers).unwrap();
        self.svm
            .send_transaction(transaction)
            .map(|_| ())
            .map_err(|failure| format!("{:?} {:?}", failure.err, failure.meta.logs))
    }

    fn send_as_creator(&mut self, instructions: &[Instruction]) -> Result<(), String> {
        let creator: Keypair = self.creator.insecure_clone();
        self.send(instructions, &[&creator])
    }

    fn new_mint(&mut self) -> Pubkey {
        let mint: Keypair = Keypair::new();
        let creator: Keypair = self.creator.insecure_clone();
        let size: usize = spl_token::state::Mint::LEN;
        let rent: u64 = self.svm.minimum_balance_for_rent_exemption(size);
        let instructions: [Instruction; 2] = [
            system_instruction::create_account(
                &creator.pubkey(),
                &mint.pubkey(),
                rent,
                size as u64,
                &spl_token::ID,
            ),
            spl_token::instruction::initialize_mint2(
                &spl_token::ID,
                &mint.pubkey(),
                &creator.pubkey(),
                None,
                6,
            )
            .unwrap(),
        ];
        self.send(&instructions, &[&creator, &mint]).unwrap();
        mint.pubkey()
    }

    fn new_token_account(&mut self, mint: Pubkey, owner: Pubkey, amount: u64) -> Pubkey {
        let account: Keypair = Keypair::new();
        let creator: Keypair = self.creator.insecure_clone();
        let size: usize = spl_token::state::Account::LEN;
        let rent: u64 = self.svm.minimum_balance_for_rent_exemption(size);
        let key: Pubkey = account.pubkey();
        let instructions: [Instruction; 3] = [
            system_instruction::create_account(
                &creator.pubkey(),
                &key,
                rent,
                size as u64,
                &spl_token::ID,
            ),
            spl_token::instruction::initialize_account3(&spl_token::ID, &key, &mint, &owner)
                .unwrap(),
            spl_token::instruction::mint_to(
                &spl_token::ID,
                &mint,
                &key,
                &creator.pubkey(),
                &[],
                amount,
            )
            .unwrap(),
        ];
        self.send(&instructions, &[&creator, &account]).unwrap();
        key
    }

    fn person(&mut self, amount: u64) -> Person {
        let keypair: Keypair = Keypair::new();
        self.svm.airdrop(&keypair.pubkey(), 10 * SOL).unwrap();
        let tokens: Pubkey = self.new_token_account(self.mint, keypair.pubkey(), amount);
        Person { keypair, tokens }
    }

    fn vault(&self) -> Pubkey {
        get_associated_token_address(&self.pool, &self.mint)
    }

    fn balance(&self, account: &Pubkey) -> u64 {
        let data: Vec<u8> = self.svm.get_account(account).unwrap().data;
        spl_token::state::Account::unpack(&data).unwrap().amount
    }

    fn pool_state(&self) -> Pool {
        let data: Vec<u8> = self.svm.get_account(&self.pool).unwrap().data;
        Pool::try_deserialize(&mut data.as_slice()).unwrap()
    }

    fn member_state(&self, person: &Person) -> Option<Member> {
        let address: Pubkey = member_address(&self.pool, &person.key());
        let account = self.svm.get_account(&address)?;
        if account.lamports == 0 {
            return None;
        }
        Some(Member::try_deserialize(&mut account.data.as_slice()).unwrap())
    }

    fn create_pool(&self, id: u64, end_time: i64) -> Instruction {
        let pool: Pubkey = pool_address(&self.creator.pubkey(), id);
        Instruction::new_with_bytes(
            commitment_pool::ID,
            &instruction::CreatePool { id, end_time }.data(),
            accounts::CreatePool {
                creator: self.creator.pubkey(),
                mint: self.mint,
                pool,
                vault: get_associated_token_address(&pool, &self.mint),
                token_program: spl_token::ID,
                associated_token_program: associated_token::ID,
                system_program: system_program::ID,
            }
            .to_account_metas(None),
        )
    }

    fn join_accounts(&self, person: &Person) -> accounts::Join {
        accounts::Join {
            owner: person.key(),
            pool: self.pool,
            member: member_address(&self.pool, &person.key()),
            owner_tokens: person.tokens,
            vault: self.vault(),
            token_program: spl_token::ID,
            system_program: system_program::ID,
        }
    }

    fn exit_accounts(&self, person: &Person) -> accounts::Exit {
        accounts::Exit {
            owner: person.key(),
            pool: self.pool,
            member: member_address(&self.pool, &person.key()),
            owner_tokens: person.tokens,
            vault: self.vault(),
            token_program: spl_token::ID,
        }
    }

    fn join(&mut self, person: &Person, amount: u64) -> Result<(), String> {
        let join: Instruction = join_with(self.join_accounts(person), amount);
        self.send(&[join], &[&person.keypair])
    }

    fn leave(&mut self, person: &Person) -> Result<(), String> {
        let leave: Instruction = leave_with(self.exit_accounts(person));
        self.send(&[leave], &[&person.keypair])
    }

    fn finish(&mut self, person: &Person) -> Result<(), String> {
        let finish: Instruction = finish_with(self.exit_accounts(person));
        self.send(&[finish], &[&person.keypair])
    }
}

fn join_with(accounts: accounts::Join, amount: u64) -> Instruction {
    let data: Vec<u8> = instruction::Join { amount }.data();
    Instruction::new_with_bytes(commitment_pool::ID, &data, accounts.to_account_metas(None))
}

fn leave_with(accounts: accounts::Exit) -> Instruction {
    let data: Vec<u8> = instruction::Leave {}.data();
    Instruction::new_with_bytes(commitment_pool::ID, &data, accounts.to_account_metas(None))
}

fn finish_with(accounts: accounts::Exit) -> Instruction {
    let data: Vec<u8> = instruction::Finish {}.data();
    Instruction::new_with_bytes(commitment_pool::ID, &data, accounts.to_account_metas(None))
}

#[track_caller]
fn assert_fails(result: Result<(), String>, reason: &str) {
    let error: String = result.expect_err("the instruction has to fail");
    assert!(error.contains(reason), "expected {reason}: {error}");
}

#[test]
fn create_pool_stores_the_terms() {
    let world: World = World::new();
    let pool: Pool = world.pool_state();
    assert_eq!(pool.creator, world.creator.pubkey());
    assert_eq!(pool.id, 7);
    assert_eq!(pool.mint, world.mint);
    assert_eq!(pool.end_time, END);
    assert_eq!(pool.total, 0);
    assert_eq!(world.balance(&world.vault()), 0);
}

#[test]
fn create_pool_needs_a_future_end_and_works_once() {
    let mut world: World = World::without_pool();
    for end_time in [START, START - 1, 0, i64::MIN] {
        let create: Instruction = world.create_pool(7, end_time);
        assert_fails(world.send_as_creator(&[create]), "EndTimeNotInFuture");
    }

    let create: Instruction = world.create_pool(7, START + 1);
    world.send_as_creator(&[create]).unwrap();
    let again: Instruction = world.create_pool(7, END);
    assert_fails(world.send_as_creator(&[again]), "already in use");
    let other: Instruction = world.create_pool(u64::MAX, i64::MAX);
    world.send_as_creator(&[other]).unwrap();
}

#[test]
fn create_pool_needs_the_signature_of_the_creator() {
    let mut world: World = World::without_pool();
    let stranger: Person = world.person(0);
    let mut create: Instruction = world.create_pool(7, END);
    create.accounts[0].is_signer = false;
    assert_fails(
        world.send(&[create], &[&stranger.keypair]),
        "AccountNotSigner",
    );
}

#[test]
fn nobody_can_block_a_pool_or_member_in_advance() {
    let mut world: World = World::without_pool();
    let stranger: Person = world.person(0);
    let alice: Person = world.person(100);
    let member: Pubkey = member_address(&world.pool, &alice.key());

    // The vault exists already and both state addresses hold lamports.
    let create_vault = Instruction::new_with_bytes(
        associated_token::ID,
        &[0],
        vec![
            AccountMeta::new(stranger.key(), true),
            AccountMeta::new(world.vault(), false),
            AccountMeta::new_readonly(world.pool, false),
            AccountMeta::new_readonly(world.mint, false),
            AccountMeta::new_readonly(system_program::ID, false),
            AccountMeta::new_readonly(spl_token::ID, false),
        ],
    );
    let fund_pool = system_instruction::transfer(&stranger.key(), &world.pool, SOL / 100);
    let fund_member = system_instruction::transfer(&stranger.key(), &member, SOL / 100);
    world
        .send(
            &[create_vault, fund_pool, fund_member],
            &[&stranger.keypair],
        )
        .unwrap();

    let create: Instruction = world.create_pool(7, END);
    world.send_as_creator(&[create]).unwrap();
    world.join(&alice, 100).unwrap();
    world.leave(&alice).unwrap();
    assert_eq!(world.balance(&alice.tokens), 100);
}

#[test]
fn penalty_is_shared_in_proportion() {
    let mut world: World = World::new();
    let alice: Person = world.person(1_000);
    let bob: Person = world.person(3_000);
    let carol: Person = world.person(1_001);
    world.join(&alice, 1_000).unwrap();
    world.join(&bob, 3_000).unwrap();
    world.join(&carol, 1_001).unwrap();
    assert_eq!(world.pool_state().total, 5_001);
    let member: Member = world.member_state(&carol).unwrap();
    assert_eq!(member.pool, world.pool);
    assert_eq!(member.owner, carol.key());
    assert_eq!(member.amount, 1_001);

    // 10 % of 1001 rounded up is 101: 25.25 for Alice, 75.75 for Bob.
    world.leave(&carol).unwrap();
    assert_eq!(world.balance(&carol.tokens), 900);
    assert_eq!(world.pool_state().total, 4_000);

    // Dave comes later and gets nothing of it.
    let dave: Person = world.person(4_000);
    world.join(&dave, 4_000).unwrap();

    world.set_time(END);
    world.finish(&dave).unwrap();
    world.finish(&alice).unwrap();
    world.finish(&bob).unwrap();
    assert_eq!(world.balance(&dave.tokens), 4_000);
    assert_eq!(world.balance(&alice.tokens), 1_025);
    assert_eq!(world.balance(&bob.tokens), 3_075);
    assert_eq!(world.pool_state().total, 0);
    assert_eq!(world.balance(&world.vault()), 1);
}

#[test]
fn joining_again_keeps_earnings_without_a_share_of_the_past() {
    let mut world: World = World::new();
    let alice: Person = world.person(10_000);
    let bob: Person = world.person(1_000);
    let carol: Person = world.person(1_000);
    world.join(&alice, 1_000).unwrap();
    world.join(&bob, 1_000).unwrap();
    world.join(&carol, 1_000).unwrap();
    world.leave(&carol).unwrap(); // 50 each, 49 after rounding down

    world.join(&alice, 9_000).unwrap();
    assert_eq!(world.member_state(&alice).unwrap().amount, 10_000);
    assert_eq!(world.pool_state().total, 11_000);

    // The penalty is on the deposit alone, and earnings are paid on leaving.
    world.leave(&alice).unwrap();
    assert_eq!(world.balance(&alice.tokens), 10_000 - 1_000 + 49);
    // The only member leaves without a penalty, with everything earned.
    world.leave(&bob).unwrap();
    assert_eq!(world.balance(&bob.tokens), 1_000 + 49 + 1_000);
    assert_eq!(world.balance(&world.vault()), 2);
}

#[test]
fn a_new_membership_starts_without_earnings() {
    let mut world: World = World::new();
    let alice: Person = world.person(1_000);
    let bob: Person = world.person(1_000);
    world.join(&alice, 1_000).unwrap();
    world.join(&bob, 1_000).unwrap();

    // Leaves and joins again in one transaction.
    let leave: Instruction = leave_with(world.exit_accounts(&alice));
    let join: Instruction = join_with(world.join_accounts(&alice), 900);
    world.send(&[leave, join], &[&alice.keypair]).unwrap();
    let member: Member = world.member_state(&alice).unwrap();
    assert_eq!((member.amount, member.earned), (900, 0));

    world.set_time(END);
    world.finish(&alice).unwrap();
    world.finish(&bob).unwrap();
    assert_eq!(world.balance(&alice.tokens), 900);
    assert_eq!(world.balance(&bob.tokens), 1_099); // 100, rounded down
}

#[test]
fn smallest_deposits_work() {
    let mut world: World = World::new();
    let alice: Person = world.person(1);
    let bob: Person = world.person(1);
    world.join(&alice, 1).unwrap();
    world.join(&bob, 1).unwrap();
    world.leave(&alice).unwrap(); // the penalty is the whole deposit
    world.leave(&bob).unwrap();
    assert_eq!(world.balance(&alice.tokens), 0);
    assert_eq!(world.balance(&bob.tokens), 2);
}

#[test]
fn times_are_exact() {
    let mut world: World = World::new();
    let alice: Person = world.person(100);
    let bob: Person = world.person(100);

    world.set_time(END - 1);
    world.join(&alice, 50).unwrap();
    world.join(&bob, 50).unwrap();
    assert_fails(world.finish(&alice), "PoolNotEnded");
    world.leave(&bob).unwrap();

    world.set_time(END);
    assert_fails(world.join(&alice, 50), "PoolEnded");
    assert_fails(world.join(&bob, 50), "PoolEnded");
    assert_fails(world.leave(&alice), "PoolEnded");
    world.finish(&alice).unwrap();
    assert_eq!(world.balance(&alice.tokens), 104); // 5, rounded down
}

#[test]
fn closing_pays_the_storage_to_the_owner_once() {
    let mut world: World = World::new();
    let alice: Person = world.person(100);
    for is_finish in [false, true] {
        world.join(&alice, 100).unwrap();
        let member: Pubkey = member_address(&world.pool, &alice.key());
        let rent: u64 = world.svm.get_balance(&member).unwrap();
        let before: u64 = world.svm.get_balance(&alice.key()).unwrap();

        // The creator pays the fee, so that the difference is exact.
        let mut exit: Instruction = leave_with(world.exit_accounts(&alice));
        if is_finish {
            world.set_time(END);
            exit = finish_with(world.exit_accounts(&alice));
        }
        let creator: Keypair = world.creator.insecure_clone();
        let twice: [Instruction; 2] = [exit.clone(), exit.clone()];
        assert_fails(
            world.send(&twice, &[&creator, &alice.keypair]),
            "AccountNotInitialized",
        );
        world.send(&[exit], &[&creator, &alice.keypair]).unwrap();

        assert!(world.member_state(&alice).is_none());
        let after: u64 = world.svm.get_balance(&alice.key()).unwrap();
        assert_eq!(after - before, rent);
        assert_eq!(world.balance(&alice.tokens), 100);
    }
}

#[test]
fn wrong_amounts_fail() {
    let mut world: World = World::new();
    let alice: Person = world.person(100);
    assert_fails(world.join(&alice, 0), "ZeroAmount");
    assert_fails(world.join(&alice, 101), "insufficient funds");
    assert!(world.member_state(&alice).is_none());
    world.join(&alice, 100).unwrap();
    assert_fails(world.join(&alice, 0), "ZeroAmount");
    assert_fails(world.join(&alice, u64::MAX), "Overflow");
}

#[test]
fn wrong_accounts_fail_in_join() {
    let mut world: World = World::new();
    let alice: Person = world.person(100);
    let bob: Person = world.person(100);
    let other_mint: Pubkey = world.new_mint();
    let wrong_mint: Pubkey = world.new_token_account(other_mint, alice.key(), 100);
    let false_vault: Pubkey = world.new_token_account(world.mint, world.pool, 0);

    let mut accounts = world.join_accounts(&alice);
    accounts.vault = false_vault;
    let join = join_with(accounts, 10);
    assert_fails(
        world.send(&[join], &[&alice.keypair]),
        "ConstraintAssociated",
    );

    let mut accounts = world.join_accounts(&alice);
    accounts.vault = alice.tokens;
    let join = join_with(accounts, 10);
    assert!(world.send(&[join], &[&alice.keypair]).is_err());

    // The vault as the source of the deposit.
    let mut accounts = world.join_accounts(&alice);
    accounts.owner_tokens = accounts.vault;
    let join = join_with(accounts, 10);
    assert!(world.send(&[join], &[&alice.keypair]).is_err());

    let mut accounts = world.join_accounts(&alice);
    accounts.owner_tokens = wrong_mint;
    let join = join_with(accounts, 10);
    assert_fails(
        world.send(&[join], &[&alice.keypair]),
        "ConstraintTokenMint",
    );

    let mut accounts = world.join_accounts(&alice);
    accounts.owner_tokens = bob.tokens;
    let join = join_with(accounts, 10);
    assert_fails(
        world.send(&[join], &[&alice.keypair]),
        "ConstraintTokenOwner",
    );

    let mut accounts = world.join_accounts(&alice);
    accounts.member = member_address(&world.pool, &bob.key());
    let join = join_with(accounts, 10);
    assert_fails(world.send(&[join], &[&alice.keypair]), "ConstraintSeeds");

    // A program that would only claim to move the tokens.
    let mut accounts = world.join_accounts(&alice);
    accounts.token_program = system_program::ID;
    let join = join_with(accounts, 10);
    assert_fails(world.send(&[join], &[&alice.keypair]), "InvalidProgramId");

    let mut join = join_with(world.join_accounts(&alice), 10);
    join.accounts[0].is_signer = false;
    assert_fails(world.send(&[join], &[&bob.keypair]), "AccountNotSigner");
}

#[test]
fn wrong_accounts_fail_in_leave_and_finish() {
    let mut world: World = World::new();
    let alice: Person = world.person(100);
    let mallory: Person = world.person(100);
    world.join(&alice, 100).unwrap();
    world.join(&mallory, 10).unwrap();

    // A second pool, in which Mallory has a deposit of the same mint.
    let create: Instruction = world.create_pool(8, END);
    world.send_as_creator(&[create]).unwrap();
    let first_pool: Pubkey = world.pool;
    world.pool = pool_address(&world.creator.pubkey(), 8);
    world.join(&mallory, 90).unwrap();
    let other = world.exit_accounts(&mallory);
    world.pool = first_pool;

    let other_mint: Pubkey = world.new_mint();
    let wrong_mint: Pubkey = world.new_token_account(other_mint, mallory.key(), 0);

    for (exit_with, time) in [
        (leave_with as fn(accounts::Exit) -> Instruction, START),
        (finish_with as fn(accounts::Exit) -> Instruction, END),
    ] {
        world.set_time(time);

        // Somebody else's membership.
        let mut accounts = world.exit_accounts(&mallory);
        accounts.member = member_address(&world.pool, &alice.key());
        let exit = exit_with(accounts);
        assert_fails(world.send(&[exit], &[&mallory.keypair]), "ConstraintSeeds");

        // The membership or the vault of another pool.
        let mut accounts = world.exit_accounts(&mallory);
        accounts.member = other.member;
        let exit = exit_with(accounts);
        assert_fails(world.send(&[exit], &[&mallory.keypair]), "ConstraintSeeds");
        let mut accounts = world.exit_accounts(&mallory);
        accounts.vault = other.vault;
        let exit = exit_with(accounts);
        assert!(world.send(&[exit], &[&mallory.keypair]).is_err());

        let mut accounts = world.exit_accounts(&mallory);
        accounts.owner_tokens = wrong_mint;
        let exit = exit_with(accounts);
        assert_fails(
            world.send(&[exit], &[&mallory.keypair]),
            "ConstraintTokenMint",
        );
        let mut accounts = world.exit_accounts(&mallory);
        accounts.owner_tokens = accounts.vault;
        let exit = exit_with(accounts);
        assert!(world.send(&[exit], &[&mallory.keypair]).is_err());

        // Without the signature of the owner.
        let mut exit = exit_with(world.exit_accounts(&alice));
        exit.accounts[0].is_signer = false;
        assert_fails(world.send(&[exit], &[&mallory.keypair]), "AccountNotSigner");
    }

    world.finish(&alice).unwrap();
    assert_eq!(world.balance(&alice.tokens), 100);
}

#[test]
fn tokens_sent_to_the_vault_change_nothing() {
    let mut world: World = World::new();
    let alice: Person = world.person(100);
    let bob: Person = world.person(100);
    world.join(&alice, 100).unwrap();
    let gift: Instruction = spl_token::instruction::transfer(
        &spl_token::ID,
        &bob.tokens,
        &world.vault(),
        &bob.key(),
        &[],
        50,
    )
    .unwrap();
    world.send(&[gift], &[&bob.keypair]).unwrap();
    assert_eq!(world.pool_state().total, 100);
    world.leave(&alice).unwrap();
    assert_eq!(world.balance(&alice.tokens), 100);
}

/// The same tokens join and leave until the earnings of one base unit pass 2^64, where the
/// 128-bit number wraps around. Nobody may be blocked or lose anything by that.
#[test]
fn endless_penalties_do_not_block_the_pool() {
    let mut world: World = World::new();
    let whale: Person = world.person(u64::MAX - 100);
    let mut small: Person = world.person(1);
    let mut next: Person = world.person(1);
    world.join(&small, 1).unwrap();
    let mut wraps: u32 = 0;

    for _ in 0..40 {
        let before: u128 = world.pool_state().earned_per_token;
        let deposit: u64 = world.balance(&whale.tokens);
        world.join(&whale, deposit).unwrap();
        world.leave(&whale).unwrap();
        let penalty: u64 = deposit.div_ceil(10);
        assert_eq!(world.balance(&whale.tokens), deposit - penalty);
        if world.pool_state().earned_per_token < before {
            wraps += 1;
        }

        // `small` leaves with the penalty and gives it back to the whale; `next` stays.
        world.join(&next, 1).unwrap();
        world.leave(&small).unwrap();
        assert_eq!(world.balance(&small.tokens), penalty);
        let back: Instruction = spl_token::instruction::transfer(
            &spl_token::ID,
            &small.tokens,
            &whale.tokens,
            &small.key(),
            &[],
            penalty - 1,
        )
        .unwrap();
        world.send(&[back], &[&small.keypair]).unwrap();
        std::mem::swap(&mut small, &mut next);

        // `small` now has the penalty of 1 that `next` paid: take it out and start again.
        let earned: u64 = 1;
        world.leave(&small).unwrap();
        assert_eq!(world.balance(&small.tokens), 1 + earned);
        let share: Instruction = spl_token::instruction::transfer(
            &spl_token::ID,
            &small.tokens,
            &next.tokens,
            &small.key(),
            &[],
            1,
        )
        .unwrap();
        // `next` kept 1 of the penalty; it goes to the whale, to hold everything constant.
        let rest: Instruction = spl_token::instruction::transfer(
            &spl_token::ID,
            &next.tokens,
            &whale.tokens,
            &next.key(),
            &[],
            1,
        )
        .unwrap();
        world
            .send(&[rest, share], &[&small.keypair, &next.keypair])
            .unwrap();
        world.join(&small, 1).unwrap();
        assert_eq!(world.balance(&world.vault()), 1);
    }
    assert!(wraps >= 2, "the number wrapped around {wraps} times");
}

/// Small deterministic random numbers (xorshift).
struct Random(u64);

impl Random {
    fn below(&mut self, limit: u64) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0 % limit
    }
}

/// What a member has to get: exact shares rounded down (lower than the exact sum by less
/// than one for each penalty) and at most the shares rounded up.
#[derive(Clone, Copy, Default)]
struct Expected {
    amount: u64,
    earned_low: u64,
    earned_high: u64,
    penalties: u64,
}

fn random_run(seed: u64, largest: u64) {
    let mut random: Random = Random(seed);
    let mut world: World = World::new();
    let start: u64 = largest * 20;
    let people: Vec<Person> = (0..5).map(|_| world.person(start)).collect();
    let mut model: Vec<Expected> = vec![Expected::default(); people.len()];

    for step in 0..150 {
        // The last steps are after the end and empty the pool.
        let is_ended: bool = step >= 145;
        let index: usize = if is_ended {
            step - 145
        } else {
            random.below(5) as usize
        };
        if is_ended {
            world.set_time(END + 5);
        }
        let person: &Person = &people[index];
        let before: u64 = world.balance(&person.tokens);

        if !is_ended && random.below(3) > 0 {
            let amount: u64 = (1 + random.below(largest)).min(before);
            if amount > 0 {
                world.join(person, amount).unwrap();
                model[index].amount += amount;
            }
        } else if model[index].amount == 0 {
            assert!(world.leave(person).is_err());
            assert!(world.finish(person).is_err());
        } else {
            let gone: Expected = std::mem::take(&mut model[index]);
            let others: u64 = model.iter().map(|member| member.amount).sum();
            let mut penalty: u64 = 0;
            if is_ended {
                world.finish(person).unwrap();
            } else {
                world.leave(person).unwrap();
                if others > 0 {
                    penalty = gone.amount.div_ceil(10);
                }
            }

            let paid: u64 = world.balance(&person.tokens) - before;
            let earned: u64 = paid + penalty - gone.amount;
            assert!(earned <= gone.earned_high, "seed {seed}, step {step}");
            assert!(
                earned + 2 * gone.penalties >= gone.earned_high,
                "seed {seed}, step {step}"
            );
            assert!(earned + gone.penalties >= gone.earned_low);

            if penalty > 0 {
                for member in model.iter_mut().filter(|member| member.amount > 0) {
                    let product: u128 = u128::from(penalty) * u128::from(member.amount);
                    member.earned_low += (product / u128::from(others)) as u64;
                    member.earned_high += product.div_ceil(u128::from(others)) as u64;
                    member.penalties += 1;
                }
            }
        }

        let total: u64 = model.iter().map(|member| member.amount).sum();
        assert_eq!(world.pool_state().total, total);
        for (person, expected) in people.iter().zip(&model) {
            let amount: u64 = world.member_state(person).map_or(0, |member| member.amount);
            assert_eq!(amount, expected.amount);
        }
    }

    assert_eq!(world.pool_state().total, 0);
}

#[test]
fn random_runs_match_the_model() {
    for seed in 1..=3 {
        random_run(seed, 10);
        random_run(seed + 100, 1_000_003);
        random_run(seed + 200, u64::MAX / 101);
    }
}
