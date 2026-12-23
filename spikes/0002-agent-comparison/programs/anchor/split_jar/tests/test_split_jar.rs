//! Runs the built program in LiteSVM. Run `./build` first.

use {
    anchor_lang::{
        prelude::Pubkey,
        solana_program::{instruction::Instruction, system_instruction, system_program},
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
    split_jar::{accounts, error::ErrorCode, instruction, Jar},
};

const SOL: u64 = 1_000_000_000;
const ID: u64 = 0x0102_0304_0506_0708;

/// A chain with the program, and people with SOL. `payer` pays all fees, so that
/// the balances of the others change only by what the program does.
struct World {
    svm: LiteSVM,
    payer: Keypair,
    creator: Keypair,
    partner: Keypair,
    stranger: Keypair,
    jar: Pubkey,
}

fn jar_address(creator: &Pubkey, id: u64) -> Pubkey {
    let seeds: &[&[u8]] = &[b"jar", creator.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(seeds, &split_jar::id()).0
}

fn open_instruction(creator: &Pubkey, partner: &Pubkey, id: u64, partner_bps: u16) -> Instruction {
    let metas = accounts::Open {
        creator: *creator,
        partner: *partner,
        jar: jar_address(creator, id),
        system_program: system_program::ID,
    }
    .to_account_metas(None);
    let data: Vec<u8> = instruction::Open { id, partner_bps }.data();
    Instruction::new_with_bytes(split_jar::id(), &data, metas)
}

fn tip_instruction(tipper: &Pubkey, jar: &Pubkey, amount: u64) -> Instruction {
    let metas = accounts::Tip {
        tipper: *tipper,
        jar: *jar,
        system_program: system_program::ID,
    }
    .to_account_metas(None);
    Instruction::new_with_bytes(split_jar::id(), &instruction::Tip { amount }.data(), metas)
}

fn withdraw_instruction(member: &Pubkey, jar: &Pubkey) -> Instruction {
    let metas = accounts::Withdraw {
        member: *member,
        jar: *jar,
    }
    .to_account_metas(None);
    Instruction::new_with_bytes(split_jar::id(), &instruction::Withdraw {}.data(), metas)
}

fn change_instruction(
    creator: &Pubkey,
    partner: &Pubkey,
    jar: &Pubkey,
    partner_bps: u16,
) -> Instruction {
    let metas = accounts::ChangeSplit {
        creator: *creator,
        partner: *partner,
        jar: *jar,
    }
    .to_account_metas(None);
    let data: Vec<u8> = instruction::ChangeSplit { partner_bps }.data();
    Instruction::new_with_bytes(split_jar::id(), &data, metas)
}

/// The text that a transaction error has for an error of the program.
fn code(error: ErrorCode) -> String {
    format!("Custom({})", u32::from(error))
}

fn anchor_code(error: anchor_lang::error::ErrorCode) -> String {
    format!("Custom({})", u32::from(error))
}

impl World {
    fn new() -> Self {
        let mut svm = LiteSVM::new();
        let program: &[u8] = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/split_jar.so"
        ));
        svm.add_program(split_jar::id(), program).unwrap();

        let people: [Keypair; 4] = std::array::from_fn(|_| Keypair::new());
        for person in &people {
            svm.airdrop(&person.pubkey(), 100 * SOL).unwrap();
        }
        let [payer, creator, partner, stranger] = people;
        let jar: Pubkey = jar_address(&creator.pubkey(), ID);

        World {
            svm,
            payer,
            creator,
            partner,
            stranger,
            jar,
        }
    }

    fn with_jar(partner_bps: u16) -> Self {
        let mut world = World::new();
        world.open(partner_bps).unwrap();
        world
    }

    fn send(&mut self, instruction: Instruction, signers: &[&Keypair]) -> Result<(), String> {
        // A new blockhash, so that a repeated transaction is not a duplicate.
        self.svm.expire_blockhash();
        let message = Message::new_with_blockhash(
            &[instruction],
            Some(&self.payer.pubkey()),
            &self.svm.latest_blockhash(),
        );
        let mut all_signers: Vec<&Keypair> = vec![&self.payer];
        all_signers.extend(signers);
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), &all_signers).unwrap();

        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!("{:?}", failure.err)),
        }
    }

    fn open(&mut self, partner_bps: u16) -> Result<(), String> {
        let creator = self.creator.insecure_clone();
        let instruction =
            open_instruction(&creator.pubkey(), &self.partner.pubkey(), ID, partner_bps);
        self.send(instruction, &[&creator])
    }

    fn tip(&mut self, amount: u64) -> Result<(), String> {
        let tipper = self.stranger.insecure_clone();
        self.send(
            tip_instruction(&tipper.pubkey(), &self.jar, amount),
            &[&tipper],
        )
    }

    fn withdraw(&mut self, member: &Keypair) -> Result<(), String> {
        self.send(withdraw_instruction(&member.pubkey(), &self.jar), &[member])
    }

    fn change_split(&mut self, partner_bps: u16) -> Result<(), String> {
        let creator = self.creator.insecure_clone();
        let partner = self.partner.insecure_clone();
        let instruction =
            change_instruction(&creator.pubkey(), &partner.pubkey(), &self.jar, partner_bps);
        self.send(instruction, &[&creator, &partner])
    }

    fn state(&self) -> Jar {
        let account = self.svm.get_account(&self.jar).unwrap();
        Jar::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    fn dues(&self) -> (u64, u64) {
        let jar: Jar = self.state();
        (jar.creator_due, jar.partner_due)
    }

    fn balance(&self, address: &Pubkey) -> u64 {
        self.svm.get_balance(address).unwrap_or(0)
    }

    fn jar_rent(&self) -> u64 {
        let size: usize = self.svm.get_account(&self.jar).unwrap().data.len();
        self.svm.minimum_balance_for_rent_exemption(size)
    }
}

fn assert_fails(result: Result<(), String>, expected: &str) {
    let error: String = result.expect_err("the instruction must fail");
    assert!(error.contains(expected), "{error} is not {expected}");
}

#[test]
fn open_stores_everything_and_creator_pays() {
    let mut world = World::new();
    let creator: Pubkey = world.creator.pubkey();
    world.open(2_500).unwrap();

    let jar: Jar = world.state();
    assert_eq!(jar.creator, creator);
    assert_eq!(jar.partner, world.partner.pubkey());
    assert_eq!(jar.id, ID);
    assert_eq!(jar.partner_bps, 2_500);
    assert_eq!(world.dues(), (0, 0));
    assert_eq!(world.balance(&world.jar), world.jar_rent());
    assert_eq!(world.balance(&creator), 100 * SOL - world.jar_rent());
}

#[test]
fn open_refuses_bad_split_same_person_and_second_time() {
    let mut world = World::new();
    assert_fails(world.open(10_001), &code(ErrorCode::InvalidSplit));
    assert_fails(world.open(u16::MAX), &code(ErrorCode::InvalidSplit));

    let creator = world.creator.insecure_clone();
    let address: Pubkey = creator.pubkey();
    let alone = open_instruction(&address, &address, ID, 1);
    assert_fails(world.send(alone, &[&creator]), &code(ErrorCode::SamePerson));

    world.open(10_000).unwrap();
    world.tip(5).unwrap();
    // "Already in use" of the System Program.
    assert_fails(world.open(0), "Custom(0)");
    assert_eq!(world.dues(), (0, 5));
}

#[test]
fn open_needs_the_creators_signature() {
    let mut world = World::new();
    let mut instruction = open_instruction(&world.creator.pubkey(), &world.partner.pubkey(), ID, 1);
    instruction.accounts[0].is_signer = false;
    let expected = anchor_code(anchor_lang::error::ErrorCode::AccountNotSigner);
    assert_fails(world.send(instruction, &[]), &expected);
}

#[test]
fn sol_sent_before_open_does_not_block_it() {
    for lamports in [SOL, 1_000_000] {
        let mut world = World::new();
        let stranger = world.stranger.insecure_clone();
        let gift = system_instruction::transfer(&stranger.pubkey(), &world.jar, lamports);
        world.send(gift, &[&stranger]).unwrap();

        world.open(5_000).unwrap();
        world.tip(100).unwrap();
        assert_eq!(world.dues(), (50, 50));
        world.withdraw(&world.creator.insecure_clone()).unwrap();
        world.withdraw(&world.partner.insecure_clone()).unwrap();
        assert_eq!(world.balance(&world.jar), lamports.max(world.jar_rent()));
    }
}

#[test]
fn tip_rounds_the_partners_part_down() {
    // partner_bps, amount, creator's part, partner's part
    let cases: [(u16, u64, u64, u64); 7] = [
        (3_333, 10, 7, 3),
        (5_000, 1, 1, 0),
        (9_999, 1, 1, 0),
        (9_999, 10_001, 2, 9_999),
        (0, 77, 77, 0),
        (10_000, 77, 0, 77),
        (1, 50 * SOL, 50 * SOL - 5_000_000, 5_000_000),
    ];
    for (partner_bps, amount, creator_part, partner_part) in cases {
        let mut world = World::with_jar(partner_bps);
        world.tip(amount).unwrap();
        assert_eq!(world.dues(), (creator_part, partner_part));
        assert_eq!(world.balance(&world.jar), world.jar_rent() + amount);
        assert_eq!(world.balance(&world.stranger.pubkey()), 100 * SOL - amount);
    }
}

#[test]
fn tip_refuses_zero_and_more_than_the_tipper_has() {
    let mut world = World::with_jar(5_000);
    assert_fails(world.tip(0), &code(ErrorCode::ZeroTip));
    // "Insufficient funds" of the System Program.
    assert_fails(world.tip(101 * SOL), "Custom(1)");
    assert_fails(world.tip(u64::MAX), "Custom(1)");
    assert_eq!(world.dues(), (0, 0));
}

#[test]
fn tip_needs_the_tippers_signature() {
    let mut world = World::with_jar(5_000);
    let mut instruction = tip_instruction(&world.stranger.pubkey(), &world.jar, 1);
    instruction.accounts[0].is_signer = false;
    let expected = anchor_code(anchor_lang::error::ErrorCode::AccountNotSigner);
    assert_fails(world.send(instruction, &[]), &expected);
}

#[test]
fn tip_refuses_another_system_program() {
    let mut world = World::with_jar(5_000);
    let stranger = world.stranger.insecure_clone();
    let mut instruction = tip_instruction(&stranger.pubkey(), &world.jar, 1);
    instruction.accounts[2].pubkey = split_jar::id();
    let expected = anchor_code(anchor_lang::error::ErrorCode::InvalidProgramId);
    assert_fails(world.send(instruction, &[&stranger]), &expected);
}

#[test]
fn members_withdraw_exactly_what_they_are_due_once() {
    let mut world = World::with_jar(3_333);
    let creator = world.creator.insecure_clone();
    let partner = world.partner.insecure_clone();
    let creator_before: u64 = world.balance(&creator.pubkey());
    world.tip(10).unwrap();
    world.tip(10).unwrap();

    world.withdraw(&partner).unwrap();
    assert_eq!(world.balance(&partner.pubkey()), 100 * SOL + 6);
    assert_eq!(world.dues(), (14, 0));
    assert_fails(world.withdraw(&partner), &code(ErrorCode::NothingDue));

    world.withdraw(&creator).unwrap();
    assert_eq!(world.balance(&creator.pubkey()), creator_before + 14);
    assert_fails(world.withdraw(&creator), &code(ErrorCode::NothingDue));

    // The empty jar keeps its rent and still works.
    assert_eq!(world.balance(&world.jar), world.jar_rent());
    world.tip(10).unwrap();
    assert_eq!(world.dues(), (7, 3));
}

#[test]
fn strangers_and_unsigned_members_cannot_withdraw() {
    let mut world = World::with_jar(5_000);
    world.tip(SOL).unwrap();
    let stranger = world.stranger.insecure_clone();
    assert_fails(world.withdraw(&stranger), &code(ErrorCode::NotMember));

    let mut instruction = withdraw_instruction(&world.creator.pubkey(), &world.jar);
    instruction.accounts[0].is_signer = false;
    let expected = anchor_code(anchor_lang::error::ErrorCode::AccountNotSigner);
    assert_fails(world.send(instruction, &[]), &expected);
    assert_eq!(world.dues(), (SOL / 2, SOL / 2));
}

#[test]
fn jars_do_not_touch_each_other() {
    let mut world = World::with_jar(5_000);
    let stranger = world.stranger.insecure_clone();
    // The creator of the first jar is the partner in the stranger's jar with the same id.
    let other = open_instruction(&stranger.pubkey(), &world.creator.pubkey(), ID, 10_000);
    world.send(other, &[&stranger]).unwrap();
    world.tip(1_000).unwrap();

    let other_jar: Pubkey = jar_address(&stranger.pubkey(), ID);
    let creator = world.creator.insecure_clone();
    let instruction = withdraw_instruction(&creator.pubkey(), &other_jar);
    let result = world.send(instruction, &[&creator]);
    assert_fails(result, &code(ErrorCode::NothingDue));
    assert_eq!(world.dues(), (500, 500));
}

#[test]
fn accounts_that_are_not_jars_are_refused() {
    let mut world = World::with_jar(5_000);
    world.tip(SOL).unwrap();
    let stranger = world.stranger.insecure_clone();

    // The bytes of a jar whose creator is the stranger, owned by another program.
    let mut account = world.svm.get_account(&world.jar).unwrap();
    account.data[8..40].copy_from_slice(stranger.pubkey().as_ref());
    account.owner = Pubkey::new_unique();
    let foreign_jar = Pubkey::new_unique();
    world.svm.set_account(foreign_jar, account.clone()).unwrap();
    let expected = anchor_code(anchor_lang::error::ErrorCode::AccountOwnedByWrongProgram);
    let instruction = withdraw_instruction(&stranger.pubkey(), &foreign_jar);
    assert_fails(world.send(instruction, &[&stranger]), &expected);

    // The same bytes at an address that is not the one of a jar.
    account.owner = split_jar::id();
    let misplaced_jar = Pubkey::new_unique();
    world.svm.set_account(misplaced_jar, account).unwrap();
    let expected = anchor_code(anchor_lang::error::ErrorCode::ConstraintSeeds);
    let withdraw = withdraw_instruction(&stranger.pubkey(), &misplaced_jar);
    assert_fails(world.send(withdraw, &[&stranger]), &expected);
    let tip = tip_instruction(&stranger.pubkey(), &misplaced_jar, 1);
    assert_fails(world.send(tip, &[&stranger]), &expected);
}

#[test]
fn change_split_applies_to_later_tips_only() {
    let mut world = World::with_jar(5_000);
    world.tip(100).unwrap();
    world.change_split(10_000).unwrap();
    assert_eq!(world.dues(), (50, 50));
    assert_eq!(world.state().partner_bps, 10_000);
    world.tip(100).unwrap();
    assert_eq!(world.dues(), (50, 150));
    world.change_split(0).unwrap();
    world.tip(100).unwrap();
    assert_eq!(world.dues(), (150, 150));

    assert_fails(world.change_split(10_001), &code(ErrorCode::InvalidSplit));
    assert_eq!(world.state().partner_bps, 0);
}

#[test]
fn change_split_needs_both_members_in_their_roles() {
    let mut world = World::with_jar(5_000);
    let creator = world.creator.insecure_clone();
    let partner = world.partner.insecure_clone();
    let stranger = world.stranger.insecure_clone();

    for unsigned in [0, 1] {
        let mut instruction =
            change_instruction(&creator.pubkey(), &partner.pubkey(), &world.jar, 1);
        instruction.accounts[unsigned].is_signer = false;
        let signer: &Keypair = if unsigned == 0 { &partner } else { &creator };
        let expected = anchor_code(anchor_lang::error::ErrorCode::AccountNotSigner);
        assert_fails(world.send(instruction, &[signer]), &expected);
    }

    for (first, second) in [
        (&creator, &stranger),
        (&stranger, &partner),
        (&partner, &creator),
        (&creator, &creator),
    ] {
        let instruction = change_instruction(&first.pubkey(), &second.pubkey(), &world.jar, 1);
        let mut signers: Vec<&Keypair> = vec![first];
        if first.pubkey() != second.pubkey() {
            signers.push(second);
        }
        assert_fails(
            world.send(instruction, &signers),
            &code(ErrorCode::NotMember),
        );
    }
    assert_eq!(world.state().partner_bps, 5_000);
}

#[test]
fn credit_handles_the_largest_amounts() {
    let mut jar = Jar {
        creator: Pubkey::new_unique(),
        partner: Pubkey::new_unique(),
        id: 0,
        partner_bps: 10_000,
        creator_due: 0,
        partner_due: 0,
        bump: 0,
    };
    jar.credit(u64::MAX).unwrap();
    assert_eq!((jar.creator_due, jar.partner_due), (0, u64::MAX));
    assert!(jar.credit(1).is_err());
}
