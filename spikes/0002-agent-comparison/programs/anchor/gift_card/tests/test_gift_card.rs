//! Tests of the built program in LiteSVM. Run `./build` first.

use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{instruction::Instruction, system_instruction, system_program},
        AccountDeserialize, InstructionData, Space, ToAccountMetas,
    },
    gift_card::{error::ErrorCode, GiftCard},
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const SOL: u64 = 1_000_000_000;
const NOW: i64 = 1_800_000_000;
const EXPIRES_AT: i64 = NOW + 1_000;
const ID: u64 = 0x0102_0304_0506_0708;
/// Fees are paid by an extra account, so that balances can be compared exactly.
const RICH: u64 = 100 * SOL;

struct World {
    svm: LiteSVM,
    fee_payer: Keypair,
    issuer: Keypair,
    recipient: Keypair,
    stranger: Keypair,
    shop: Pubkey,
    card: Pubkey,
}

fn card_address(issuer: &Pubkey, id: u64) -> Pubkey {
    Pubkey::find_program_address(
        &[b"card", issuer.as_ref(), &id.to_le_bytes()],
        &gift_card::id(),
    )
    .0
}

fn create_ix(issuer: &Pubkey, recipient: &Pubkey, id: u64, amount: u64, end: i64) -> Instruction {
    Instruction::new_with_bytes(
        gift_card::id(),
        &gift_card::instruction::Create {
            id,
            amount,
            expires_at: end,
        }
        .data(),
        gift_card::accounts::Create {
            issuer: *issuer,
            recipient: *recipient,
            card: card_address(issuer, id),
            system_program: system_program::ID,
        }
        .to_account_metas(None),
    )
}

fn top_up_ix(payer: &Pubkey, card: &Pubkey, amount: u64) -> Instruction {
    Instruction::new_with_bytes(
        gift_card::id(),
        &gift_card::instruction::TopUp { amount }.data(),
        gift_card::accounts::TopUp {
            payer: *payer,
            card: *card,
            system_program: system_program::ID,
        }
        .to_account_metas(None),
    )
}

fn spend_ix(recipient: &Pubkey, shop: &Pubkey, card: &Pubkey, amount: u64) -> Instruction {
    Instruction::new_with_bytes(
        gift_card::id(),
        &gift_card::instruction::Spend { amount }.data(),
        gift_card::accounts::Spend {
            recipient: *recipient,
            shop: *shop,
            card: *card,
        }
        .to_account_metas(None),
    )
}

fn refund_ix(issuer: &Pubkey, card: &Pubkey) -> Instruction {
    Instruction::new_with_bytes(
        gift_card::id(),
        &gift_card::instruction::Refund {}.data(),
        gift_card::accounts::Refund {
            issuer: *issuer,
            card: *card,
        }
        .to_account_metas(None),
    )
}

/// Expects the given error of the program.
#[track_caller]
fn assert_error(result: Result<(), String>, error: ErrorCode) {
    let code: u32 = error.into();
    let message: String = result.expect_err("the transaction must fail");
    assert!(message.contains(&format!("Custom({code})")), "{message}");
}

impl World {
    fn new() -> Self {
        let mut svm = LiteSVM::new();
        let bytes = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/gift_card.so"
        ));
        svm.add_program(gift_card::id(), bytes).unwrap();
        let issuer = Keypair::new();
        let mut world = World {
            card: card_address(&issuer.pubkey(), ID),
            svm,
            fee_payer: Keypair::new(),
            issuer,
            recipient: Keypair::new(),
            stranger: Keypair::new(),
            shop: Pubkey::new_unique(),
        };
        for key in [
            world.fee_payer.pubkey(),
            world.issuer.pubkey(),
            world.recipient.pubkey(),
            world.stranger.pubkey(),
            world.shop,
        ] {
            world.svm.airdrop(&key, RICH).unwrap();
        }
        world.set_time(NOW);
        world
    }

    fn with_card(amount: u64) -> Self {
        let mut world = World::new();
        world.create(amount, EXPIRES_AT).unwrap();
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    fn send(&mut self, instructions: &[Instruction], signers: &[&Keypair]) -> Result<(), String> {
        self.svm.expire_blockhash();
        let message = Message::new_with_blockhash(
            instructions,
            Some(&self.fee_payer.pubkey()),
            &self.svm.latest_blockhash(),
        );
        let mut all: Vec<&Keypair> = vec![&self.fee_payer];
        all.extend(signers);
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), &all).unwrap();
        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!("{:?}", failure.err)),
        }
    }

    fn create(&mut self, amount: u64, end: i64) -> Result<(), String> {
        let issuer = self.issuer.insecure_clone();
        let ix = create_ix(&issuer.pubkey(), &self.recipient.pubkey(), ID, amount, end);
        self.send(&[ix], &[&issuer])
    }

    fn top_up(&mut self, amount: u64) -> Result<(), String> {
        let payer = self.stranger.insecure_clone();
        let ix = top_up_ix(&payer.pubkey(), &self.card, amount);
        self.send(&[ix], &[&payer])
    }

    fn spend_to(&mut self, shop: Pubkey, amount: u64) -> Result<(), String> {
        let recipient = self.recipient.insecure_clone();
        let ix = spend_ix(&recipient.pubkey(), &shop, &self.card, amount);
        self.send(&[ix], &[&recipient])
    }

    fn spend(&mut self, amount: u64) -> Result<(), String> {
        self.spend_to(self.shop, amount)
    }

    fn refund(&mut self) -> Result<(), String> {
        let issuer = self.issuer.insecure_clone();
        let ix = refund_ix(&issuer.pubkey(), &self.card);
        self.send(&[ix], &[&issuer])
    }

    fn lamports(&self, key: &Pubkey) -> u64 {
        self.svm.get_balance(key).unwrap_or(0)
    }

    fn rent(&self) -> u64 {
        self.svm
            .minimum_balance_for_rent_exemption(8 + GiftCard::INIT_SPACE)
    }

    fn state(&self) -> GiftCard {
        let account = self.svm.get_account(&self.card).unwrap();
        GiftCard::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    fn is_closed(&self) -> bool {
        match self.svm.get_account(&self.card) {
            None => true,
            Some(account) => account.lamports == 0 && account.data.is_empty(),
        }
    }

    /// The card holds exactly its balance and the lamports for its storage.
    #[track_caller]
    fn assert_balance(&self, balance: u64) {
        assert_eq!(self.state().balance, balance);
        assert_eq!(self.lamports(&self.card), self.rent() + balance);
    }
}

#[test]
fn create_stores_fields_and_moves_the_amount() {
    let world = World::with_card(5 * SOL);

    let card = world.state();
    assert_eq!(card.issuer, world.issuer.pubkey());
    assert_eq!(card.recipient, world.recipient.pubkey());
    assert_eq!(card.id, ID);
    assert_eq!(card.expires_at, EXPIRES_AT);
    world.assert_balance(5 * SOL);
    assert_eq!(
        world.lamports(&world.issuer.pubkey()),
        RICH - 5 * SOL - world.rent()
    );
}

#[test]
fn create_checks_its_arguments() {
    let mut world = World::new();
    assert_error(world.create(0, EXPIRES_AT), ErrorCode::ZeroAmount);
    assert_error(world.create(1, NOW), ErrorCode::ExpiryNotInFuture);
    assert_error(world.create(1, i64::MIN), ErrorCode::ExpiryNotInFuture);
    assert!(world.create(RICH, EXPIRES_AT).is_err());
    assert!(world.is_closed());
    world.create(1, NOW + 1).unwrap();
}

#[test]
fn create_cannot_replace_a_card() {
    let mut world = World::with_card(SOL);
    assert!(world.create(1, EXPIRES_AT + 1).is_err());
    world.assert_balance(SOL);
}

#[test]
fn create_needs_the_signature_of_the_issuer() {
    let mut world = World::new();
    let mut ix = create_ix(
        &world.issuer.pubkey(),
        &world.recipient.pubkey(),
        ID,
        SOL,
        EXPIRES_AT,
    );
    ix.accounts[0].is_signer = false;
    assert!(world.send(&[ix], &[]).is_err());
}

#[test]
fn create_rejects_the_address_of_another_card() {
    let mut world = World::new();
    let stranger = world.stranger.insecure_clone();
    let mut ix = create_ix(&stranger.pubkey(), &stranger.pubkey(), ID, SOL, EXPIRES_AT);
    ix.accounts[2].pubkey = world.card;
    assert!(world.send(&[ix], &[&stranger]).is_err());
}

#[test]
fn lamports_sent_ahead_do_not_block_or_change_a_card() {
    for prefund in [1_000_000, 10 * SOL] {
        let mut world = World::new();
        let stranger = world.stranger.insecure_clone();
        let gift = system_instruction::transfer(&stranger.pubkey(), &world.card, prefund);
        world.send(&[gift], &[&stranger]).unwrap();

        world.create(SOL, EXPIRES_AT).unwrap();
        assert_eq!(world.state().balance, SOL);
        assert_eq!(world.lamports(&world.card), world.rent().max(prefund) + SOL);

        assert_error(world.spend(SOL + 1), ErrorCode::InsufficientBalance);
        world.spend(SOL).unwrap();
        world.set_time(EXPIRES_AT + 1);
        world.refund().unwrap();
        assert!(world.is_closed());
        assert_eq!(world.lamports(&world.issuer.pubkey()), RICH - SOL + prefund);
    }
}

#[test]
fn anybody_tops_up_until_the_last_second() {
    let mut world = World::with_card(SOL);
    world.top_up(1).unwrap();
    world.set_time(EXPIRES_AT);
    world.top_up(SOL).unwrap();
    world.assert_balance(2 * SOL + 1);
    assert_eq!(world.lamports(&world.stranger.pubkey()), RICH - SOL - 1);

    world.set_time(EXPIRES_AT + 1);
    assert_error(world.top_up(1), ErrorCode::Expired);
    world.assert_balance(2 * SOL + 1);
}

#[test]
fn top_up_checks_the_amount() {
    let mut world = World::with_card(SOL);
    assert_error(world.top_up(0), ErrorCode::ZeroAmount);
    assert_error(world.top_up(u64::MAX), ErrorCode::BalanceOverflow);
    assert!(world.top_up(RICH + 1).is_err());
    world.assert_balance(SOL);
}

#[test]
fn recipient_spends_everything_until_the_last_second() {
    let mut world = World::with_card(3 * SOL);
    world.spend(SOL).unwrap();
    world.assert_balance(2 * SOL);

    world.set_time(EXPIRES_AT);
    world.spend(2 * SOL).unwrap();
    world.assert_balance(0);
    assert_eq!(world.lamports(&world.shop), RICH + 3 * SOL);

    // An empty card stays usable.
    world.top_up(5).unwrap();
    world.spend(5).unwrap();
    world.assert_balance(0);
}

#[test]
fn spend_checks_amount_and_time() {
    let mut world = World::with_card(SOL);
    assert_error(world.spend(0), ErrorCode::ZeroAmount);
    assert_error(world.spend(SOL + 1), ErrorCode::InsufficientBalance);
    assert_error(world.spend(u64::MAX), ErrorCode::InsufficientBalance);
    world.set_time(EXPIRES_AT + 1);
    assert_error(world.spend(1), ErrorCode::Expired);
    world.assert_balance(SOL);
}

#[test]
fn only_the_recipient_spends() {
    let mut world = World::with_card(SOL);
    for thief in [
        world.stranger.insecure_clone(),
        world.issuer.insecure_clone(),
    ] {
        let ix = spend_ix(&thief.pubkey(), &thief.pubkey(), &world.card, 1);
        assert_error(world.send(&[ix], &[&thief]), ErrorCode::NotRecipient);
    }

    let mut unsigned = spend_ix(&world.recipient.pubkey(), &world.shop, &world.card, 1);
    unsigned.accounts[0].is_signer = false;
    assert!(world.send(&[unsigned], &[]).is_err());
    world.assert_balance(SOL);
}

#[test]
fn shop_can_be_anybody_but_the_card() {
    let mut world = World::with_card(5 * SOL);
    let recipient = world.recipient.pubkey();
    let issuer = world.issuer.pubkey();
    let issuer_before = world.lamports(&issuer);

    world.spend_to(recipient, SOL).unwrap();
    assert_eq!(world.lamports(&recipient), RICH + SOL);
    world.spend_to(issuer, SOL).unwrap();
    assert_eq!(world.lamports(&issuer), issuer_before + SOL);

    // An address without an account yet.
    let fresh = Pubkey::new_unique();
    world.spend_to(fresh, SOL).unwrap();
    assert_eq!(world.lamports(&fresh), SOL);

    assert_error(world.spend_to(world.card, SOL), ErrorCode::ShopIsCard);
    world.assert_balance(2 * SOL);
}

#[test]
fn a_card_can_pay_another_card_without_changing_its_balance() {
    let mut world = World::with_card(SOL);
    let stranger = world.stranger.insecure_clone();
    let other = card_address(&stranger.pubkey(), 1);
    let ix = create_ix(&stranger.pubkey(), &stranger.pubkey(), 1, SOL, EXPIRES_AT);
    world.send(&[ix], &[&stranger]).unwrap();

    world.spend_to(other, SOL).unwrap();
    world.assert_balance(0);
    let account = world.svm.get_account(&other).unwrap();
    let state = GiftCard::try_deserialize(&mut account.data.as_slice()).unwrap();
    assert_eq!(state.balance, SOL);
    assert_eq!(account.lamports, world.rent() + 2 * SOL);
}

#[test]
fn refund_returns_everything_after_the_last_second() {
    let mut world = World::with_card(3 * SOL);
    world.spend(SOL).unwrap();
    world.top_up(7).unwrap();
    assert_error(world.refund(), ErrorCode::NotExpired);
    world.set_time(EXPIRES_AT);
    assert_error(world.refund(), ErrorCode::NotExpired);

    world.set_time(EXPIRES_AT + 1);
    world.refund().unwrap();
    assert!(world.is_closed());
    assert_eq!(world.lamports(&world.issuer.pubkey()), RICH - SOL + 7);

    assert!(world.refund().is_err());
    assert!(world.spend(1).is_err());
    assert!(world.top_up(1).is_err());
}

#[test]
fn an_empty_card_is_refunded_too() {
    let mut world = World::with_card(SOL);
    world.spend(SOL).unwrap();
    world.set_time(EXPIRES_AT + 1);
    world.refund().unwrap();
    assert!(world.is_closed());
    assert_eq!(world.lamports(&world.issuer.pubkey()), RICH - SOL);
}

#[test]
fn only_the_issuer_gets_the_refund() {
    let mut world = World::with_card(SOL);
    world.set_time(EXPIRES_AT + 1);
    for thief in [
        world.stranger.insecure_clone(),
        world.recipient.insecure_clone(),
    ] {
        let ix = refund_ix(&thief.pubkey(), &world.card);
        assert_error(world.send(&[ix], &[&thief]), ErrorCode::NotIssuer);
    }

    let mut unsigned = refund_ix(&world.issuer.pubkey(), &world.card);
    unsigned.accounts[0].is_signer = false;
    assert!(world.send(&[unsigned], &[]).is_err());
    world.assert_balance(SOL);
}

#[test]
fn a_closed_card_cannot_be_revived_in_the_same_transaction() {
    let mut world = World::with_card(SOL);
    world.set_time(EXPIRES_AT + 1);
    let issuer = world.issuer.insecure_clone();
    let refund = refund_ix(&issuer.pubkey(), &world.card);
    let revive = system_instruction::transfer(&issuer.pubkey(), &world.card, SOL);
    world
        .send(&[refund.clone(), revive, refund], &[&issuer])
        .expect_err("the second refund must fail");
    world.assert_balance(SOL);
}

#[test]
fn a_forged_card_is_rejected() {
    let mut world = World::with_card(SOL);
    let mut account = world.svm.get_account(&world.card).unwrap();

    // The right data at the wrong address.
    let forged = Pubkey::new_unique();
    world.svm.set_account(forged, account.clone()).unwrap();
    let recipient = world.recipient.insecure_clone();
    let ix = spend_ix(&recipient.pubkey(), &world.shop, &forged, 1);
    assert!(world.send(&[ix], &[&recipient]).is_err());

    // The right address and data, but another owner.
    account.owner = system_program::ID;
    world.svm.set_account(world.card, account).unwrap();
    assert!(world.spend(1).is_err());
}
