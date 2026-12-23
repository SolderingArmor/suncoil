//! Runs the built program in LiteSVM: normal use, limits and misuse.

use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{
            instruction::{AccountMeta, Instruction},
            system_program,
        },
        AccountDeserialize, AccountSerialize, InstructionData, ToAccountMetas,
    },
    bounty::{Bounty, BountyError},
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const SOL: u64 = 1_000_000_000;
const REWARD: u64 = 5 * SOL;
const BOND: u64 = 2 * SOL;
const WORK_SECONDS: i64 = 1_000;
const START: i64 = 1_800_000_000;
const ID: u64 = 0x0102_0304_0506_0708;

/// A chain with the program and four people; a separate account pays all fees.
struct World {
    svm: LiteSVM,
    fee_payer: Keypair,
    poster: Keypair,
    judge: Keypair,
    worker: Keypair,
    stranger: Keypair,
}

/// Address of a bounty, from the seeds in the specification.
fn bounty_address(poster: &Pubkey, id: u64) -> Pubkey {
    let seeds: [&[u8]; 3] = [b"bounty", poster.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(&seeds, &bounty::id()).0
}

/// Number that a transaction reports for an error of the program.
fn code(error: BountyError) -> u32 {
    error.into()
}

impl World {
    fn new() -> Self {
        let mut svm = LiteSVM::new();
        let bytes = include_bytes!(concat!(env!("CARGO_TARGET_TMPDIR"), "/../deploy/bounty.so"));
        svm.add_program(bounty::id(), bytes).unwrap();

        let mut world = World {
            svm,
            fee_payer: Keypair::new(),
            poster: Keypair::new(),
            judge: Keypair::new(),
            worker: Keypair::new(),
            stranger: Keypair::new(),
        };

        for key in [
            world.fee_payer.pubkey(),
            world.poster.pubkey(),
            world.judge.pubkey(),
            world.worker.pubkey(),
            world.stranger.pubkey(),
        ] {
            world.svm.airdrop(&key, 100 * SOL).unwrap();
        }

        world.set_time(START);
        world
    }

    /// A world with a bounty that nobody has accepted.
    fn posted() -> Self {
        let mut world = World::new();
        world.post(REWARD, BOND, WORK_SECONDS).unwrap();
        world
    }

    /// A world with a bounty that the worker has accepted at `START`.
    fn accepted() -> Self {
        let mut world = World::posted();
        world.accept().unwrap();
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    fn address(&self) -> Pubkey {
        bounty_address(&self.poster.pubkey(), ID)
    }

    fn balance(&self, key: &Pubkey) -> u64 {
        self.svm.get_balance(key).unwrap_or(0)
    }

    /// Balances of poster, judge, worker and bounty.
    fn balances(&self) -> [u64; 4] {
        [
            self.balance(&self.poster.pubkey()),
            self.balance(&self.judge.pubkey()),
            self.balance(&self.worker.pubkey()),
            self.balance(&self.address()),
        ]
    }

    fn state(&self) -> Bounty {
        let account = self.svm.get_account(&self.address()).unwrap();
        Bounty::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    fn is_closed(&self) -> bool {
        match self.svm.get_account(&self.address()) {
            None => true,
            Some(account) => account.lamports == 0 && account.data.is_empty(),
        }
    }

    /// Sends instructions; a failure is given as its text.
    fn send(&mut self, instructions: &[Instruction], signers: &[&Keypair]) -> Result<(), String> {
        self.svm.expire_blockhash();
        let message = Message::new_with_blockhash(
            instructions,
            Some(&self.fee_payer.pubkey()),
            &self.svm.latest_blockhash(),
        );
        let mut all_signers: Vec<&Keypair> = vec![&self.fee_payer];
        all_signers.extend(signers);
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), &all_signers).unwrap();

        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!("{:?}", failure.err)),
        }
    }

    fn post_instruction(&self, reward: u64, bond: u64, work_seconds: i64) -> Instruction {
        Instruction::new_with_bytes(
            bounty::id(),
            &bounty::instruction::Post {
                id: ID,
                reward,
                bond,
                work_seconds,
            }
            .data(),
            bounty::accounts::Post {
                poster: self.poster.pubkey(),
                judge: self.judge.pubkey(),
                bounty: self.address(),
                system_program: system_program::ID,
            }
            .to_account_metas(None),
        )
    }

    fn accept_instruction(&self, worker: &Pubkey) -> Instruction {
        Instruction::new_with_bytes(
            bounty::id(),
            &bounty::instruction::Accept {}.data(),
            bounty::accounts::Accept {
                worker: *worker,
                bounty: self.address(),
                system_program: system_program::ID,
            }
            .to_account_metas(None),
        )
    }

    fn approve_instruction(&self, poster: &Pubkey, worker: &Pubkey) -> Instruction {
        Instruction::new_with_bytes(
            bounty::id(),
            &bounty::instruction::Approve {}.data(),
            bounty::accounts::Approve {
                poster: *poster,
                worker: *worker,
                bounty: self.address(),
            }
            .to_account_metas(None),
        )
    }

    fn decide_instruction(
        &self,
        judge: &Pubkey,
        poster: &Pubkey,
        worker: &Pubkey,
        worker_part: u64,
    ) -> Instruction {
        Instruction::new_with_bytes(
            bounty::id(),
            &bounty::instruction::Decide { worker_part }.data(),
            bounty::accounts::Decide {
                judge: *judge,
                poster: *poster,
                worker: *worker,
                bounty: self.address(),
            }
            .to_account_metas(None),
        )
    }

    fn expire_instruction(&self, poster: &Pubkey) -> Instruction {
        Instruction::new_with_bytes(
            bounty::id(),
            &bounty::instruction::Expire {}.data(),
            bounty::accounts::Expire {
                poster: *poster,
                bounty: self.address(),
            }
            .to_account_metas(None),
        )
    }

    fn cancel_instruction(&self, poster: &Pubkey) -> Instruction {
        Instruction::new_with_bytes(
            bounty::id(),
            &bounty::instruction::Cancel {}.data(),
            bounty::accounts::Cancel {
                poster: *poster,
                bounty: self.address(),
            }
            .to_account_metas(None),
        )
    }

    fn post(&mut self, reward: u64, bond: u64, work_seconds: i64) -> Result<(), String> {
        let instruction = self.post_instruction(reward, bond, work_seconds);
        let poster = self.poster.insecure_clone();
        self.send(&[instruction], &[&poster])
    }

    fn accept(&mut self) -> Result<(), String> {
        let worker = self.worker.insecure_clone();
        self.accept_by(&worker)
    }

    fn accept_by(&mut self, worker: &Keypair) -> Result<(), String> {
        let instruction = self.accept_instruction(&worker.pubkey());
        self.send(&[instruction], &[worker])
    }

    fn approve(&mut self) -> Result<(), String> {
        let poster = self.poster.insecure_clone();
        let instruction = self.approve_instruction(&poster.pubkey(), &self.worker.pubkey());
        self.send(&[instruction], &[&poster])
    }

    fn decide(&mut self, worker_part: u64) -> Result<(), String> {
        let judge = self.judge.insecure_clone();
        let instruction = self.decide_instruction(
            &judge.pubkey(),
            &self.poster.pubkey(),
            &self.worker.pubkey(),
            worker_part,
        );
        self.send(&[instruction], &[&judge])
    }

    fn expire(&mut self) -> Result<(), String> {
        let poster = self.poster.insecure_clone();
        let instruction = self.expire_instruction(&poster.pubkey());
        self.send(&[instruction], &[&poster])
    }

    fn cancel(&mut self) -> Result<(), String> {
        let poster = self.poster.insecure_clone();
        let instruction = self.cancel_instruction(&poster.pubkey());
        self.send(&[instruction], &[&poster])
    }
}

/// The call failed with exactly this error number.
#[track_caller]
fn assert_code(result: Result<(), String>, expected: u32) {
    let text = result.expect_err("the call must fail");
    assert!(
        text.contains(&format!("Custom({expected})")),
        "expected {expected}, got {text}"
    );
}

#[track_caller]
fn assert_error(result: Result<(), String>, expected: BountyError) {
    assert_code(result, code(expected));
}

#[test]
fn post_stores_terms_and_moves_reward() {
    let mut world = World::new();
    let before = world.balances();
    world.post(REWARD, BOND, WORK_SECONDS).unwrap();
    let after = world.balances();

    let state = world.state();
    assert_eq!(state.poster, world.poster.pubkey());
    assert_eq!(state.judge, world.judge.pubkey());
    assert_eq!(state.worker, Pubkey::default());
    assert_eq!(state.id, ID);
    assert_eq!(state.reward, REWARD);
    assert_eq!(state.bond, BOND);
    assert_eq!(state.work_seconds, WORK_SECONDS);
    assert_eq!(state.deadline, 0);

    let size = world.svm.get_account(&world.address()).unwrap().data.len();
    let storage = world.svm.minimum_balance_for_rent_exemption(size);
    assert_eq!(after[3], storage + REWARD);
    assert_eq!(before[0] - after[0], storage + REWARD);
}

#[test]
fn post_rejects_bad_terms() {
    let mut world = World::new();
    assert_error(world.post(0, BOND, WORK_SECONDS), BountyError::RewardIsZero);
    assert_error(
        world.post(REWARD, BOND, 0),
        BountyError::WorkTimeNotPositive,
    );
    assert_error(
        world.post(REWARD, BOND, -1),
        BountyError::WorkTimeNotPositive,
    );
    assert!(world.post(1_000 * SOL, BOND, WORK_SECONDS).is_err());
    assert!(world.is_closed());
}

#[test]
fn post_cannot_replace_a_bounty() {
    let mut world = World::posted();
    assert!(world.post(1, 0, 1).is_err());
    assert_eq!(world.state().reward, REWARD);
}

#[test]
fn post_needs_signature_and_right_address() {
    let mut world = World::new();
    let mut unsigned = world.post_instruction(REWARD, BOND, WORK_SECONDS);
    for meta in unsigned.accounts.iter_mut() {
        meta.is_signer = false;
    }
    assert!(world.send(&[unsigned], &[]).is_err());

    let mut misplaced = world.post_instruction(REWARD, BOND, WORK_SECONDS);
    let other = bounty_address(&world.poster.pubkey(), ID + 1);
    for meta in misplaced.accounts.iter_mut() {
        if meta.pubkey == world.address() {
            meta.pubkey = other;
        }
    }
    let poster = world.poster.insecure_clone();
    assert!(world.send(&[misplaced], &[&poster]).is_err());
}

/// Lamports sent to the address in advance neither block it nor count as reward.
#[test]
fn prefunded_address_works() {
    for gift in [1_000_000, 10 * SOL] {
        let mut world = World::new();
        let address = world.address();
        world.svm.airdrop(&address, gift).unwrap();
        world.post(REWARD, BOND, WORK_SECONDS).unwrap();
        world.accept().unwrap();
        assert!(world.balance(&address) >= REWARD + BOND + gift.min(1_000_000));

        let before = world.balances();
        world.approve().unwrap();
        let after = world.balances();
        assert_eq!(after[2] - before[2], REWARD + BOND);
        assert!(world.is_closed());
    }
}

#[test]
fn accept_moves_bond_and_starts_time() {
    let mut world = World::posted();
    world.set_time(START + 77);
    let before = world.balances();
    world.accept().unwrap();
    let after = world.balances();

    assert_eq!(world.state().worker, world.worker.pubkey());
    assert_eq!(world.state().deadline, START + 77 + WORK_SECONDS);
    assert_eq!(before[2] - after[2], BOND);
    assert_eq!(after[3] - before[3], BOND);
}

#[test]
fn accept_works_once_and_not_for_poster() {
    let mut world = World::posted();
    let poster = world.poster.insecure_clone();
    let stranger = world.stranger.insecure_clone();

    assert_error(world.accept_by(&poster), BountyError::PosterCannotBeWorker);
    world.accept().unwrap();
    assert_error(world.accept_by(&stranger), BountyError::AlreadyAccepted);
    assert_error(world.accept(), BountyError::AlreadyAccepted);
    assert_eq!(world.state().worker, world.worker.pubkey());
}

#[test]
fn accept_needs_signature_and_money() {
    let mut world = World::posted();
    let mut instruction = world.accept_instruction(&world.worker.pubkey());
    instruction.accounts[0].is_signer = false;
    assert!(world.send(&[instruction], &[]).is_err());

    let pauper = Keypair::new();
    world.svm.airdrop(&pauper.pubkey(), SOL).unwrap();
    assert!(world.accept_by(&pauper).is_err());
    assert_eq!(world.state().worker, Pubkey::default());
}

/// Terms that nobody can meet do not lock the reward.
#[test]
fn impossible_terms_can_be_cancelled() {
    let mut world = World::new();
    world.post(REWARD, 0, i64::MAX).unwrap();
    assert_error(world.accept(), BountyError::Overflow);
    world.cancel().unwrap();

    world.post(REWARD, u64::MAX, WORK_SECONDS).unwrap();
    assert!(world.accept().is_err());
    world.cancel().unwrap();
    assert_eq!(world.balance(&world.poster.pubkey()), 100 * SOL);
}

#[test]
fn approve_pays_worker_before_and_after_deadline() {
    for time in [START, START + WORK_SECONDS + 1] {
        let mut world = World::accepted();
        world.set_time(time);
        world.approve().unwrap();
        assert!(world.is_closed());
        assert_eq!(world.balances(), [95 * SOL, 100 * SOL, 105 * SOL, 0]);
    }
}

#[test]
fn approve_without_bond() {
    let mut world = World::new();
    world.post(REWARD, 0, WORK_SECONDS).unwrap();
    world.accept().unwrap();
    world.approve().unwrap();
    assert_eq!(world.balances(), [95 * SOL, 100 * SOL, 105 * SOL, 0]);
}

#[test]
fn approve_rejects_misuse() {
    let mut world = World::posted();
    let poster = world.poster.insecure_clone();
    let worker = world.worker.insecure_clone();
    let stranger = world.stranger.insecure_clone();

    // Nobody has accepted: neither a person nor the zero address can be paid.
    assert_error(world.approve(), BountyError::WrongWorker);
    let zero = world.approve_instruction(&poster.pubkey(), &Pubkey::default());
    assert!(world.send(&[zero], &[&poster]).is_err());

    world.accept().unwrap();
    let wrong_worker = world.approve_instruction(&poster.pubkey(), &stranger.pubkey());
    assert_error(
        world.send(&[wrong_worker], &[&poster]),
        BountyError::WrongWorker,
    );
    let by_worker = world.approve_instruction(&worker.pubkey(), &worker.pubkey());
    assert_error(
        world.send(&[by_worker], &[&worker]),
        BountyError::WrongPoster,
    );
    let mut unsigned = world.approve_instruction(&poster.pubkey(), &worker.pubkey());
    unsigned.accounts[0].is_signer = false;
    assert_code(world.send(&[unsigned], &[]), 3010);
    assert_eq!(world.state().worker, worker.pubkey());
}

#[test]
fn decide_divides_everything() {
    for worker_part in [0, 1, 3 * SOL, REWARD + BOND] {
        let mut world = World::accepted();
        // The deadline itself still counts.
        world.set_time(START + WORK_SECONDS);
        world.decide(worker_part).unwrap();
        assert!(world.is_closed());
        assert_eq!(
            world.balances(),
            [
                95 * SOL + REWARD + BOND - worker_part,
                100 * SOL,
                98 * SOL + worker_part,
                0
            ]
        );
    }
}

#[test]
fn decide_rejects_misuse() {
    let mut world = World::posted();
    let poster = world.poster.pubkey();
    let judge = world.judge.insecure_clone();
    let worker = world.worker.insecure_clone();
    let stranger = world.stranger.insecure_clone();

    let zero = world.decide_instruction(&judge.pubkey(), &poster, &Pubkey::default(), 0);
    assert!(world.send(&[zero], &[&judge]).is_err());

    world.accept().unwrap();
    assert_error(world.decide(REWARD + BOND + 1), BountyError::PartTooLarge);
    assert_error(world.decide(u64::MAX), BountyError::PartTooLarge);

    let by_worker = world.decide_instruction(&worker.pubkey(), &poster, &worker.pubkey(), 1);
    assert_error(
        world.send(&[by_worker], &[&worker]),
        BountyError::WrongJudge,
    );
    let wrong_poster =
        world.decide_instruction(&judge.pubkey(), &stranger.pubkey(), &worker.pubkey(), 1);
    assert_error(
        world.send(&[wrong_poster], &[&judge]),
        BountyError::WrongPoster,
    );
    let wrong_worker = world.decide_instruction(&judge.pubkey(), &poster, &stranger.pubkey(), 1);
    assert_error(
        world.send(&[wrong_worker], &[&judge]),
        BountyError::WrongWorker,
    );
    let mut unsigned = world.decide_instruction(&judge.pubkey(), &poster, &worker.pubkey(), 1);
    unsigned.accounts[0].is_signer = false;
    assert_code(world.send(&[unsigned], &[]), 3010);

    world.set_time(START + WORK_SECONDS + 1);
    assert_error(world.decide(1), BountyError::DeadlinePassed);
}

/// The specification lets the judge also be the poster or the worker.
#[test]
fn judge_can_have_a_second_role() {
    let mut world = World::new();
    world.judge = world.poster.insecure_clone();
    world.post(REWARD, BOND, WORK_SECONDS).unwrap();
    world.accept().unwrap();
    world.decide(SOL).unwrap();
    assert_eq!(world.balance(&world.poster.pubkey()), 101 * SOL);
    assert_eq!(world.balance(&world.worker.pubkey()), 99 * SOL);

    let mut world = World::new();
    world.judge = world.worker.insecure_clone();
    world.post(REWARD, BOND, WORK_SECONDS).unwrap();
    world.accept().unwrap();
    world.decide(SOL).unwrap();
    assert_eq!(world.balance(&world.poster.pubkey()), 101 * SOL);
    assert_eq!(world.balance(&world.worker.pubkey()), 99 * SOL);
}

#[test]
fn expire_only_after_deadline() {
    let mut world = World::accepted();
    world.set_time(START + WORK_SECONDS);
    assert_error(world.expire(), BountyError::DeadlineNotPassed);
    world.set_time(START + WORK_SECONDS + 1);
    world.expire().unwrap();
    assert!(world.is_closed());
    assert_eq!(world.balances(), [102 * SOL, 100 * SOL, 98 * SOL, 0]);
}

#[test]
fn expire_rejects_misuse() {
    let mut world = World::posted();
    let poster = world.poster.pubkey();
    let stranger = world.stranger.insecure_clone();
    assert_error(world.expire(), BountyError::NotAccepted);

    world.accept().unwrap();
    world.set_time(START + WORK_SECONDS + 1);
    let by_stranger = world.expire_instruction(&stranger.pubkey());
    assert_error(
        world.send(&[by_stranger], &[&stranger]),
        BountyError::WrongPoster,
    );
    let mut unsigned = world.expire_instruction(&poster);
    unsigned.accounts[0].is_signer = false;
    assert_code(world.send(&[unsigned], &[]), 3010);
}

#[test]
fn cancel_returns_reward_only_before_acceptance() {
    let mut world = World::posted();
    let poster = world.poster.pubkey();
    let stranger = world.stranger.insecure_clone();
    let by_stranger = world.cancel_instruction(&stranger.pubkey());
    assert_error(
        world.send(&[by_stranger], &[&stranger]),
        BountyError::WrongPoster,
    );
    let mut unsigned = world.cancel_instruction(&poster);
    unsigned.accounts[0].is_signer = false;
    assert_code(world.send(&[unsigned], &[]), 3010);

    world.cancel().unwrap();
    assert!(world.is_closed());
    assert_eq!(world.balances(), [100 * SOL, 100 * SOL, 100 * SOL, 0]);

    let mut world = World::accepted();
    assert_error(world.cancel(), BountyError::AlreadyAccepted);
    world.set_time(START + WORK_SECONDS + 1);
    assert_error(world.cancel(), BountyError::AlreadyAccepted);
}

/// A closed bounty pays only once, also within one transaction and when it gets lamports again.
#[test]
fn closed_bounty_cannot_be_used_again() {
    let mut world = World::accepted();
    let poster = world.poster.insecure_clone();
    let worker = world.worker.pubkey();
    let approve = world.approve_instruction(&poster.pubkey(), &worker);
    let refund = anchor_lang::solana_program::system_instruction::transfer(
        &poster.pubkey(),
        &world.address(),
        20 * SOL,
    );

    let twice = [approve.clone(), refund, approve];
    assert_code(world.send(&twice, &[&poster]), 3007);

    world.approve().unwrap();
    assert!(world.approve().is_err());
    assert!(world.accept().is_err());

    // The number is free again and starts without a worker.
    world.post(REWARD, BOND, WORK_SECONDS).unwrap();
    assert_eq!(world.state().worker, Pubkey::default());
    assert_eq!(world.state().deadline, 0);
}

/// Accounts with the right data but a wrong owner or address are refused.
#[test]
fn forged_bounty_is_refused() {
    let mut world = World::accepted();
    let worker = world.worker.insecure_clone();
    let real = world.svm.get_account(&world.address()).unwrap();

    let mut forged_state = world.state();
    forged_state.judge = worker.pubkey();
    let mut data: Vec<u8> = Vec::new();
    forged_state.try_serialize(&mut data).unwrap();

    for (owner, expected) in [(system_program::ID, 3007), (bounty::id(), 2006)] {
        let address = Pubkey::new_unique();
        let mut forged = real.clone();
        forged.owner = owner;
        forged.data = data.clone();
        world.svm.set_account(address, forged).unwrap();

        let mut instruction = world.decide_instruction(
            &worker.pubkey(),
            &world.poster.pubkey(),
            &worker.pubkey(),
            1,
        );
        for meta in instruction.accounts.iter_mut() {
            if meta.pubkey == world.address() {
                *meta = AccountMeta::new(address, false);
            }
        }
        assert_code(world.send(&[instruction], &[&worker]), expected);
    }
}

/// A worker who has emptied the wallet in the meantime can still be paid.
#[test]
fn empty_wallets_are_paid() {
    let mut world = World::accepted();
    let worker = world.worker.pubkey();
    let mut account = world.svm.get_account(&worker).unwrap();
    account.lamports = 0;
    world.svm.set_account(worker, account).unwrap();

    world.decide(SOL).unwrap();
    assert_eq!(world.balance(&worker), SOL);
}
