//! Tests of the built program in LiteSVM. Run `./build` first.

use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{instruction::Instruction, system_instruction, system_program},
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    guarded_vault::{accounts, error::VaultError, instruction, Vault},
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const SOL: u64 = 1_000_000_000;
const DELAY: i64 = 100;
const START: i64 = 1_800_000_000;
const ID: u64 = 7;

/// Outcome of a transaction: the logs if it failed.
type Outcome = Result<(), String>;

/// A chain with one vault of `owner`, guarded by `guardian`.
struct World {
    svm: LiteSVM,
    owner: Keypair,
    guardian: Keypair,
    stranger: Keypair,
    vault: Pubkey,
}

fn vault_address(creator: &Pubkey, id: u64) -> Pubkey {
    let seeds: &[&[u8]] = &[b"vault", creator.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(seeds, &guarded_vault::id()).0
}

fn build(accounts: impl ToAccountMetas, data: impl InstructionData) -> Instruction {
    Instruction::new_with_bytes(
        guarded_vault::id(),
        &data.data(),
        accounts.to_account_metas(None),
    )
}

/// The transaction failed with exactly this error of the program.
#[track_caller]
fn assert_error(outcome: Outcome, error: VaultError) {
    let logs: String = outcome.expect_err("the transaction should fail");
    let expected: String = format!("Error Number: {}.", u32::from(error));
    assert!(logs.contains(&expected), "expected {expected} in {logs}");
}

/// The transaction failed with an error of Anchor of this name.
#[track_caller]
fn assert_anchor_error(outcome: Outcome, name: &str) {
    let logs: String = outcome.expect_err("the transaction should fail");
    assert!(logs.contains(name), "expected {name} in {logs}");
}

impl World {
    /// No vault yet.
    fn empty() -> World {
        let mut svm = LiteSVM::new();
        let program: &[u8] = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/guarded_vault.so"
        ));
        svm.add_program(guarded_vault::id(), program).unwrap();

        let owner = Keypair::new();
        let guardian = Keypair::new();
        let stranger = Keypair::new();
        for person in [&owner, &guardian, &stranger] {
            svm.airdrop(&person.pubkey(), 100 * SOL).unwrap();
        }

        let vault: Pubkey = vault_address(&owner.pubkey(), ID);
        let mut world = World {
            svm,
            owner,
            guardian,
            stranger,
            vault,
        };
        world.set_time(START);
        world
    }

    /// A vault with 10 SOL.
    fn new() -> World {
        let mut world = World::empty();
        world.create(DELAY).unwrap();
        world.deposit(10 * SOL).unwrap();
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    /// The first signer pays the fee.
    fn send(&mut self, instruction: Instruction, signers: &[&Keypair]) -> Outcome {
        self.svm.expire_blockhash();
        let message = Message::new_with_blockhash(
            &[instruction],
            Some(&signers[0].pubkey()),
            &self.svm.latest_blockhash(),
        );
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), signers).unwrap();
        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!("{:?} {:?}", failure.err, failure.meta.logs)),
        }
    }

    fn state(&self) -> Vault {
        let account = self.svm.get_account(&self.vault).unwrap();
        Vault::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    fn lamports(&self, address: &Pubkey) -> u64 {
        self.svm.get_balance(address).unwrap_or(0)
    }

    /// The account holds its rent and exactly `balance`.
    #[track_caller]
    fn assert_solvent(&self) {
        let size: usize = self.svm.get_account(&self.vault).unwrap().data.len();
        let rent: u64 = self.svm.minimum_balance_for_rent_exemption(size);
        assert_eq!(self.lamports(&self.vault), rent + self.state().balance);
    }

    #[track_caller]
    fn assert_no_request(&self) {
        let state: Vault = self.state();
        assert_eq!(state.request_amount, 0);
        assert_eq!(state.request_to, Pubkey::default());
        assert_eq!(state.request_ready_at, 0);
    }

    fn create_with(&mut self, guardian: Pubkey, delay: i64) -> Outcome {
        let owner = self.owner.insecure_clone();
        let accounts = accounts::Create {
            creator: owner.pubkey(),
            guardian,
            vault: self.vault,
            system_program: system_program::ID,
        };
        self.send(
            build(accounts, instruction::Create { id: ID, delay }),
            &[&owner],
        )
    }

    fn create(&mut self, delay: i64) -> Outcome {
        self.create_with(self.guardian.pubkey(), delay)
    }

    fn deposit(&mut self, amount: u64) -> Outcome {
        let payer = self.stranger.insecure_clone();
        let accounts = accounts::Deposit {
            payer: payer.pubkey(),
            vault: self.vault,
            system_program: system_program::ID,
        };
        self.send(build(accounts, instruction::Deposit { amount }), &[&payer])
    }

    fn request_as(&mut self, signer: &Keypair, amount: u64, to: Pubkey) -> Outcome {
        let accounts = accounts::OwnerOnly {
            owner: signer.pubkey(),
            vault: self.vault,
        };
        self.send(
            build(accounts, instruction::Request { amount, to }),
            &[signer],
        )
    }

    fn request(&mut self, amount: u64, to: Pubkey) -> Outcome {
        self.request_as(&self.owner.insecure_clone(), amount, to)
    }

    fn execute_as(&mut self, signer: &Keypair, to: Pubkey) -> Outcome {
        let accounts = accounts::Execute {
            owner: signer.pubkey(),
            to,
            vault: self.vault,
        };
        self.send(build(accounts, instruction::Execute {}), &[signer])
    }

    fn execute(&mut self, to: Pubkey) -> Outcome {
        self.execute_as(&self.owner.insecure_clone(), to)
    }

    fn freeze_as(&mut self, signer: &Keypair) -> Outcome {
        let accounts = accounts::Freeze {
            guardian: signer.pubkey(),
            vault: self.vault,
        };
        self.send(build(accounts, instruction::Freeze {}), &[signer])
    }

    fn freeze(&mut self) -> Outcome {
        self.freeze_as(&self.guardian.insecure_clone())
    }

    fn unfreeze_as(&mut self, owner: &Keypair, guardian: &Keypair) -> Outcome {
        let accounts = accounts::Unfreeze {
            owner: owner.pubkey(),
            guardian: guardian.pubkey(),
            vault: self.vault,
        };
        self.send(
            build(accounts, instruction::Unfreeze {}),
            &[owner, guardian],
        )
    }

    fn propose_as(&mut self, signer: &Keypair, new_owner: Pubkey) -> Outcome {
        let accounts = accounts::OwnerOnly {
            owner: signer.pubkey(),
            vault: self.vault,
        };
        self.send(
            build(accounts, instruction::ProposeOwner { new_owner }),
            &[signer],
        )
    }

    fn propose(&mut self, new_owner: Pubkey) -> Outcome {
        self.propose_as(&self.owner.insecure_clone(), new_owner)
    }

    fn accept_as(&mut self, signer: &Keypair) -> Outcome {
        let accounts = accounts::AcceptOwner {
            new_owner: signer.pubkey(),
            vault: self.vault,
        };
        self.send(build(accounts, instruction::AcceptOwner {}), &[signer])
    }
}

#[test]
fn create_stores_everything() {
    let mut world = World::empty();
    world.create(DELAY).unwrap();

    let state: Vault = world.state();
    assert_eq!(state.creator, world.owner.pubkey());
    assert_eq!(state.id, ID);
    assert_eq!(state.owner, world.owner.pubkey());
    assert_eq!(state.pending_owner, Pubkey::default());
    assert_eq!(state.guardian, world.guardian.pubkey());
    assert_eq!(state.delay, DELAY);
    assert!(!state.frozen);
    assert_eq!(state.balance, 0);
    world.assert_no_request();
    world.assert_solvent();
}

#[test]
fn create_refuses_bad_values_and_a_second_time() {
    let mut world = World::empty();
    let owner: Pubkey = world.owner.pubkey();
    let guardian: Pubkey = world.guardian.pubkey();

    assert_error(world.create(-1), VaultError::NegativeDelay);
    assert_error(world.create_with(owner, DELAY), VaultError::InvalidGuardian);
    assert_error(
        world.create_with(Pubkey::default(), DELAY),
        VaultError::InvalidGuardian,
    );

    world.create_with(guardian, 0).unwrap();
    assert!(world.create(DELAY).is_err());
    assert_eq!(world.state().delay, 0);
}

#[test]
fn create_only_at_the_address_of_the_creator() {
    let mut world = World::empty();
    let stranger = world.stranger.insecure_clone();
    let accounts = accounts::Create {
        creator: stranger.pubkey(),
        guardian: world.guardian.pubkey(),
        vault: world.vault,
        system_program: system_program::ID,
    };
    let data = instruction::Create {
        id: ID,
        delay: DELAY,
    };
    assert_anchor_error(
        world.send(build(accounts, data), &[&stranger]),
        "ConstraintSeeds",
    );
}

#[test]
fn sol_sent_to_the_address_does_not_block_create_and_does_not_count() {
    let mut world = World::empty();
    let stranger = world.stranger.insecure_clone();
    let gift = system_instruction::transfer(&stranger.pubkey(), &world.vault, SOL);
    world.send(gift.clone(), &[&stranger]).unwrap();
    world.create(0).unwrap();
    world.send(gift, &[&stranger]).unwrap();

    assert_eq!(world.state().balance, 0);
    let owner: Pubkey = world.owner.pubkey();
    world.request(1, owner).unwrap();
    assert_error(world.execute(owner), VaultError::InsufficientBalance);
}

#[test]
fn deposit_counts() {
    let mut world = World::new();
    world.deposit(5).unwrap();
    assert_eq!(world.state().balance, 10 * SOL + 5);
    world.assert_solvent();

    assert_error(world.deposit(0), VaultError::ZeroAmount);
    assert!(world.deposit(1_000 * SOL).is_err());
    assert_eq!(world.state().balance, 10 * SOL + 5);
}

#[test]
fn request_is_paid_once_and_only_after_the_delay() {
    let mut world = World::new();
    let to: Pubkey = Pubkey::new_unique();
    world.request(4 * SOL, to).unwrap();
    let state: Vault = world.state();
    assert_eq!(state.request_amount, 4 * SOL);
    assert_eq!(state.request_to, to);
    assert_eq!(state.request_ready_at, START + DELAY);
    assert_eq!(state.balance, 10 * SOL);

    world.set_time(START + DELAY - 1);
    assert_error(world.execute(to), VaultError::TooEarly);

    world.set_time(START + DELAY);
    world.execute(to).unwrap();
    assert_eq!(world.lamports(&to), 4 * SOL);
    assert_eq!(world.state().balance, 6 * SOL);
    world.assert_no_request();
    world.assert_solvent();

    assert_error(world.execute(to), VaultError::NoRequest);
    assert_eq!(world.lamports(&to), 4 * SOL);
}

#[test]
fn everything_can_be_paid_to_the_owner() {
    let mut world = World::new();
    let owner: Pubkey = world.owner.pubkey();
    world.request(10 * SOL, owner).unwrap();
    world.set_time(START + DELAY);
    let before: u64 = world.lamports(&owner);
    world.execute(owner).unwrap();

    // The fee of a transaction with one signature is 5000 lamports.
    assert_eq!(world.lamports(&owner), before + 10 * SOL - 5_000);
    assert_eq!(world.state().balance, 0);
    world.assert_solvent();
}

#[test]
fn execute_refuses_other_recipients_and_signers() {
    let mut world = World::new();
    let to: Pubkey = Pubkey::new_unique();
    world.request(SOL, to).unwrap();
    world.set_time(START + DELAY);

    let owner: Pubkey = world.owner.pubkey();
    let vault: Pubkey = world.vault;
    assert_error(world.execute(owner), VaultError::WrongRecipient);
    assert_error(world.execute(vault), VaultError::WrongRecipient);

    let stranger = world.stranger.insecure_clone();
    let guardian = world.guardian.insecure_clone();
    assert_error(world.execute_as(&stranger, to), VaultError::NotOwner);
    assert_error(world.execute_as(&guardian, to), VaultError::NotOwner);
}

#[test]
fn a_request_above_the_balance_waits_for_deposits() {
    let mut world = World::new();
    let to: Pubkey = Pubkey::new_unique();
    world.request(10 * SOL + 1, to).unwrap();
    world.set_time(START + DELAY);
    // The rent of the vault could pay this, but it is not part of the balance.
    assert_error(world.execute(to), VaultError::InsufficientBalance);

    world.deposit(1).unwrap();
    world.execute(to).unwrap();
    assert_eq!(world.lamports(&to), 10 * SOL + 1);
    world.assert_solvent();
}

#[test]
fn request_refuses_bad_values_and_signers() {
    let mut world = World::new();
    let to: Pubkey = Pubkey::new_unique();
    let vault: Pubkey = world.vault;
    let stranger = world.stranger.insecure_clone();
    let guardian = world.guardian.insecure_clone();

    assert_error(world.request(0, to), VaultError::ZeroAmount);
    assert_error(world.request(SOL, vault), VaultError::VaultIsRecipient);
    assert_error(world.request_as(&stranger, SOL, to), VaultError::NotOwner);
    assert_error(world.request_as(&guardian, SOL, to), VaultError::NotOwner);
    world.assert_no_request();
}

#[test]
fn a_new_request_replaces_the_old_one_and_waits_again() {
    let mut world = World::new();
    let first: Pubkey = Pubkey::new_unique();
    let second: Pubkey = Pubkey::new_unique();
    world.request(SOL, first).unwrap();
    world.set_time(START + DELAY);
    world.request(2 * SOL, second).unwrap();

    assert_error(world.execute(first), VaultError::WrongRecipient);
    assert_error(world.execute(second), VaultError::TooEarly);
    world.set_time(START + 2 * DELAY);
    world.execute(second).unwrap();
    assert_eq!(world.lamports(&first), 0);
    assert_eq!(world.lamports(&second), 2 * SOL);
}

#[test]
fn a_delay_beyond_the_clock_does_not_wrap_around() {
    let mut world = World::empty();
    world.create(i64::MAX).unwrap();
    assert_error(
        world.request(SOL, Pubkey::new_unique()),
        VaultError::Overflow,
    );
}

#[test]
fn freeze_deletes_the_request_and_stops_payments() {
    let mut world = World::new();
    let to: Pubkey = Pubkey::new_unique();
    let owner = world.owner.insecure_clone();
    let guardian = world.guardian.insecure_clone();
    world.request(SOL, to).unwrap();
    world.set_time(START + DELAY);
    world.freeze().unwrap();

    assert!(world.state().frozen);
    world.assert_no_request();
    assert_error(world.execute(to), VaultError::Frozen);
    assert_error(world.request(SOL, to), VaultError::Frozen);
    world.deposit(SOL).unwrap();
    world.freeze().unwrap();

    world.unfreeze_as(&owner, &guardian).unwrap();
    assert!(!world.state().frozen);
    assert_error(world.execute(to), VaultError::NoRequest);
    world.request(SOL, to).unwrap();
    assert_error(world.execute(to), VaultError::TooEarly);
}

#[test]
fn freeze_and_unfreeze_need_the_right_signers() {
    let mut world = World::new();
    let owner = world.owner.insecure_clone();
    let guardian = world.guardian.insecure_clone();
    let stranger = world.stranger.insecure_clone();

    assert_error(world.freeze_as(&owner), VaultError::NotGuardian);
    assert_error(world.freeze_as(&stranger), VaultError::NotGuardian);
    world.freeze().unwrap();
    assert_error(
        world.unfreeze_as(&owner, &stranger),
        VaultError::NotGuardian,
    );
    assert_error(
        world.unfreeze_as(&stranger, &guardian),
        VaultError::NotOwner,
    );

    // The right addresses, but one of them does not sign.
    for (signer, silent) in [(&owner, 1), (&guardian, 0)] {
        let accounts = accounts::Unfreeze {
            owner: owner.pubkey(),
            guardian: guardian.pubkey(),
            vault: world.vault,
        };
        let mut unsigned: Instruction = build(accounts, instruction::Unfreeze {});
        unsigned.accounts[silent].is_signer = false;
        assert_anchor_error(world.send(unsigned, &[signer]), "AccountNotSigner");
    }
    assert!(world.state().frozen);
}

#[test]
fn owner_signature_is_required() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    let to: Pubkey = stranger.pubkey();
    world.request(SOL, to).unwrap();
    world.set_time(START + DELAY);

    let owner: Pubkey = world.owner.pubkey();
    let vault: Pubkey = world.vault;
    let instructions: [Instruction; 3] = [
        build(
            accounts::Execute { owner, to, vault },
            instruction::Execute {},
        ),
        build(
            accounts::OwnerOnly { owner, vault },
            instruction::Request { amount: 1, to },
        ),
        build(
            accounts::OwnerOnly { owner, vault },
            instruction::ProposeOwner { new_owner: to },
        ),
    ];
    for mut unsigned in instructions {
        unsigned.accounts[0].is_signer = false;
        assert_anchor_error(world.send(unsigned, &[&stranger]), "AccountNotSigner");
    }
}

#[test]
fn ownership_moves_in_two_steps() {
    let mut world = World::new();
    let owner = world.owner.insecure_clone();
    let stranger = world.stranger.insecure_clone();
    world.request(SOL, owner.pubkey()).unwrap();
    world.propose(stranger.pubkey()).unwrap();
    assert_eq!(world.state().owner, owner.pubkey());
    assert_eq!(world.state().pending_owner, stranger.pubkey());
    assert_error(world.accept_as(&owner), VaultError::NotProposedOwner);

    world.accept_as(&stranger).unwrap();
    assert_eq!(world.state().owner, stranger.pubkey());
    assert_eq!(world.state().pending_owner, Pubkey::default());
    world.assert_no_request();
    assert_error(world.accept_as(&stranger), VaultError::NotProposedOwner);

    // The old owner, although still the creator, has lost all rights.
    assert_error(world.request(SOL, owner.pubkey()), VaultError::NotOwner);
    assert_error(world.propose(owner.pubkey()), VaultError::NotOwner);
    world.request_as(&stranger, SOL, stranger.pubkey()).unwrap();
    world.set_time(START + DELAY);
    world.execute_as(&stranger, stranger.pubkey()).unwrap();
    world.assert_solvent();
}

#[test]
fn proposals_are_replaced_and_taken_back() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    let guardian = world.guardian.insecure_clone();

    assert_error(
        world.propose_as(&stranger, stranger.pubkey()),
        VaultError::NotOwner,
    );
    assert_error(
        world.propose(guardian.pubkey()),
        VaultError::GuardianCannotOwn,
    );

    world.propose(stranger.pubkey()).unwrap();
    world.propose(Pubkey::new_unique()).unwrap();
    assert_error(world.accept_as(&stranger), VaultError::NotProposedOwner);

    world.propose(stranger.pubkey()).unwrap();
    world.propose(Pubkey::default()).unwrap();
    assert_eq!(world.state().pending_owner, Pubkey::default());
    assert_error(world.accept_as(&stranger), VaultError::NotProposedOwner);
}

#[test]
fn a_new_owner_does_not_end_a_freeze() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    world.freeze().unwrap();
    world.propose(stranger.pubkey()).unwrap();
    world.accept_as(&stranger).unwrap();

    assert!(world.state().frozen);
    assert_error(
        world.request_as(&stranger, SOL, stranger.pubkey()),
        VaultError::Frozen,
    );
}

#[test]
fn accounts_that_are_not_vaults_are_refused() {
    let mut world = World::new();
    let owner: Pubkey = world.owner.pubkey();

    // A perfect copy of the data that another program owns.
    let mut forged = world.svm.get_account(&world.vault).unwrap();
    forged.owner = system_program::ID;
    let forged_address: Pubkey = Pubkey::new_unique();
    world.svm.set_account(forged_address, forged).unwrap();
    world.vault = forged_address;
    assert_anchor_error(world.request(SOL, owner), "AccountOwnedByWrongProgram");
    assert_anchor_error(world.deposit(SOL), "AccountOwnedByWrongProgram");
}
