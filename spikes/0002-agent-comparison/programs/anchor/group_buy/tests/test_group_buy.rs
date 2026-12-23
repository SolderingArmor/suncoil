//! Tests of the built program in LiteSVM. Run `./build` first.

use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{
            instruction::{AccountMeta, Instruction},
            program_option::COption,
            program_pack::Pack,
            system_instruction, system_program,
        },
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    anchor_spl::{
        associated_token::{
            get_associated_token_address, spl_associated_token_account::instruction as ata,
        },
        token::spl_token::{self, state as token_state},
    },
    group_buy::{accounts, error::ErrorCode, instruction, Order, Sale},
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const START: i64 = 1_000_000;
const DEADLINE: i64 = START + 1_000;
const PRICE: u64 = 7;
const FUNDS: u64 = 1_000;

type Outcome = Result<(), String>;

/// A chain with one mint and one seller with a token account.
struct World {
    svm: LiteSVM,
    mint_authority: Keypair,
    mint: Pubkey,
    seller: Keypair,
    seller_tokens: Pubkey,
}

impl World {
    fn new() -> Self {
        let mut svm: LiteSVM = LiteSVM::new();
        let bytes: &[u8] = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/group_buy.so"
        ));
        svm.add_program(group_buy::id(), bytes).unwrap();

        let mint_authority: Keypair = Keypair::new();
        svm.airdrop(&mint_authority.pubkey(), 100_000_000_000)
            .unwrap();

        let mut world: World = World {
            svm,
            mint_authority,
            mint: Pubkey::default(),
            seller: Keypair::new(),
            seller_tokens: Pubkey::default(),
        };
        world.set_time(START);
        world.mint = world.new_mint();
        let (seller, seller_tokens) = world.new_person(0);
        world.seller = seller;
        world.seller_tokens = seller_tokens;
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    fn send(&mut self, instruction: Instruction, signers: &[&Keypair]) -> Outcome {
        self.send_all(&[instruction], signers)
    }

    /// The first signer pays the fee.
    fn send_all(&mut self, instructions: &[Instruction], signers: &[&Keypair]) -> Outcome {
        self.svm.expire_blockhash();
        let message: Message = Message::new_with_blockhash(
            instructions,
            Some(&signers[0].pubkey()),
            &self.svm.latest_blockhash(),
        );
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), signers).unwrap();

        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!(
                "{:?} {}",
                failure.err,
                failure.meta.logs.join("\n")
            )),
        }
    }

    fn new_token_program_account(
        &mut self,
        size: usize,
        setup: impl Fn(&Pubkey) -> Instruction,
    ) -> Pubkey {
        let payer: Keypair = self.mint_authority.insecure_clone();
        let account: Keypair = Keypair::new();
        let create: Instruction = system_instruction::create_account(
            &payer.pubkey(),
            &account.pubkey(),
            self.svm.minimum_balance_for_rent_exemption(size),
            size as u64,
            &spl_token::ID,
        );
        self.send_all(&[create, setup(&account.pubkey())], &[&payer, &account])
            .unwrap();
        account.pubkey()
    }

    fn new_mint(&mut self) -> Pubkey {
        let authority: Pubkey = self.mint_authority.pubkey();
        self.new_token_program_account(token_state::Mint::LEN, |mint| {
            spl_token::instruction::initialize_mint2(&spl_token::ID, mint, &authority, None, 6)
                .unwrap()
        })
    }

    /// A token account that is not the associated one.
    fn new_tokens(&mut self, mint: Pubkey, owner: Pubkey, amount: u64) -> Pubkey {
        let tokens: Pubkey = self.new_token_program_account(token_state::Account::LEN, |account| {
            spl_token::instruction::initialize_account3(&spl_token::ID, account, &mint, &owner)
                .unwrap()
        });
        self.mint_to(mint, tokens, amount);
        tokens
    }

    fn mint_to(&mut self, mint: Pubkey, tokens: Pubkey, amount: u64) {
        let authority: Keypair = self.mint_authority.insecure_clone();
        let mint_to: Instruction = spl_token::instruction::mint_to(
            &spl_token::ID,
            &mint,
            &tokens,
            &authority.pubkey(),
            &[],
            amount,
        )
        .unwrap();
        self.send(mint_to, &[&authority]).unwrap();
    }

    fn new_person(&mut self, amount: u64) -> (Keypair, Pubkey) {
        let person: Keypair = Keypair::new();
        self.svm.airdrop(&person.pubkey(), 1_000_000_000).unwrap();
        let tokens: Pubkey = self.new_tokens(self.mint, person.pubkey(), amount);
        (person, tokens)
    }

    fn balance(&self, tokens: Pubkey) -> u64 {
        let account = self.svm.get_account(&tokens).unwrap();
        let state = token_state::Account::unpack(&account.data).unwrap();
        assert_eq!(state.close_authority, COption::None);
        state.amount
    }

    fn sale_address(&self, id: u64) -> Pubkey {
        let seller: Pubkey = self.seller.pubkey();
        let seeds: [&[u8]; 3] = [b"sale", seller.as_ref(), &id.to_le_bytes()];
        Pubkey::find_program_address(&seeds, &group_buy::id()).0
    }

    fn vault(&self, id: u64) -> Pubkey {
        get_associated_token_address(&self.sale_address(id), &self.mint)
    }

    fn sale(&self, id: u64) -> Sale {
        let account = self.svm.get_account(&self.sale_address(id)).unwrap();
        Sale::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    fn order_state(&self, id: u64, buyer: Pubkey) -> Option<Order> {
        let address: Pubkey = order_address(self.sale_address(id), buyer);
        let account = self.svm.get_account(&address)?;
        if account.lamports == 0 {
            return None;
        }
        Some(Order::try_deserialize(&mut account.data.as_slice()).unwrap())
    }

    fn open(&mut self, id: u64, price: u64, min: u64, max: u64, deadline: i64) -> Outcome {
        let open: Instruction = build(
            instruction::OpenSale {
                id,
                unit_price: price,
                min_units: min,
                max_units: max,
                deadline,
            },
            accounts::OpenSale {
                seller: self.seller.pubkey(),
                mint: self.mint,
                sale: self.sale_address(id),
                vault: self.vault(id),
                token_program: spl_token::ID,
                associated_token_program: anchor_spl::associated_token::ID,
                system_program: system_program::ID,
            },
        );
        let seller: Keypair = self.seller.insecure_clone();
        self.send(open, &[&seller])
    }

    /// Sale 1: at least 10, at most 20 units.
    fn open_default(&mut self) {
        self.open(1, PRICE, 10, 20, DEADLINE).unwrap();
    }

    fn order_accounts(&self, id: u64, buyer: Pubkey, buyer_tokens: Pubkey) -> accounts::PlaceOrder {
        accounts::PlaceOrder {
            buyer,
            sale: self.sale_address(id),
            order: order_address(self.sale_address(id), buyer),
            buyer_tokens,
            vault: self.vault(id),
            token_program: spl_token::ID,
            system_program: system_program::ID,
        }
    }

    fn order(&mut self, id: u64, buyer: &Keypair, tokens: Pubkey, units: u64) -> Outcome {
        let accounts = self.order_accounts(id, buyer.pubkey(), tokens);
        self.send(build(instruction::Order { units }, accounts), &[buyer])
    }

    fn claim_accounts(&self, id: u64) -> accounts::Claim {
        accounts::Claim {
            seller: self.seller.pubkey(),
            sale: self.sale_address(id),
            seller_tokens: self.seller_tokens,
            vault: self.vault(id),
            token_program: spl_token::ID,
        }
    }

    fn claim(&mut self, id: u64) -> Outcome {
        let accounts = self.claim_accounts(id);
        let seller: Keypair = self.seller.insecure_clone();
        self.send(build(instruction::Claim {}, accounts), &[&seller])
    }

    fn refund_accounts(&self, id: u64, buyer: Pubkey, buyer_tokens: Pubkey) -> accounts::Refund {
        accounts::Refund {
            buyer,
            sale: self.sale_address(id),
            order: order_address(self.sale_address(id), buyer),
            buyer_tokens,
            vault: self.vault(id),
            token_program: spl_token::ID,
        }
    }

    fn refund(&mut self, id: u64, buyer: &Keypair, tokens: Pubkey) -> Outcome {
        let accounts = self.refund_accounts(id, buyer.pubkey(), tokens);
        self.send(build(instruction::Refund {}, accounts), &[buyer])
    }
}

fn order_address(sale: Pubkey, buyer: Pubkey) -> Pubkey {
    let seeds: [&[u8]; 3] = [b"order", sale.as_ref(), buyer.as_ref()];
    Pubkey::find_program_address(&seeds, &group_buy::id()).0
}

fn build(data: impl InstructionData, accounts: impl ToAccountMetas) -> Instruction {
    Instruction::new_with_bytes(
        group_buy::id(),
        &data.data(),
        accounts.to_account_metas(None),
    )
}

/// The instruction failed with this error, not for another reason.
#[track_caller]
fn assert_fails(outcome: Outcome, error: ErrorCode) {
    assert_fails_with(outcome, &format!("Custom({})", u32::from(error)));
}

#[track_caller]
fn assert_fails_with(outcome: Outcome, text: &str) {
    let message: String = outcome.expect_err("the instruction must fail");
    assert!(message.contains(text), "expected {text}, got: {message}");
}

#[test]
fn successful_sale_pays_the_seller_once() {
    let mut world: World = World::new();
    world.open_default();
    let (alice, alice_tokens) = world.new_person(FUNDS);
    let (bob, bob_tokens) = world.new_person(FUNDS);

    let sale: Sale = world.sale(1);
    assert_eq!(sale.seller, world.seller.pubkey());
    assert_eq!((sale.id, sale.mint), (1, world.mint));
    assert_eq!(
        (sale.unit_price, sale.min_units, sale.max_units),
        (PRICE, 10, 20)
    );
    assert_eq!(
        (sale.units, sale.deadline, sale.claimed),
        (0, DEADLINE, false)
    );

    world.order(1, &alice, alice_tokens, 4).unwrap();
    world.order(1, &alice, alice_tokens, 3).unwrap();
    world.set_time(DEADLINE - 1);
    world.order(1, &bob, bob_tokens, 3).unwrap();

    let order: Order = world.order_state(1, alice.pubkey()).unwrap();
    assert_eq!(
        (order.sale, order.buyer),
        (world.sale_address(1), alice.pubkey())
    );
    assert_eq!(order.units, 7);
    assert_eq!(world.sale(1).units, 10);
    assert_eq!(world.balance(alice_tokens), FUNDS - 7 * PRICE);
    assert_eq!(world.balance(world.vault(1)), 10 * PRICE);

    assert_fails(world.claim(1), ErrorCode::DeadlineNotReached);
    world.set_time(DEADLINE);
    assert_fails(
        world.order(1, &bob, bob_tokens, 1),
        ErrorCode::DeadlinePassed,
    );
    assert_fails(
        world.refund(1, &alice, alice_tokens),
        ErrorCode::MinUnitsReached,
    );

    // A gift to the vault is not part of the price and allows no second claim.
    world.mint_to(world.mint, world.vault(1), 500);
    world.claim(1).unwrap();
    assert_eq!(world.balance(world.seller_tokens), 10 * PRICE);
    assert!(world.sale(1).claimed);
    assert_fails(world.claim(1), ErrorCode::AlreadyClaimed);
    assert_fails(
        world.refund(1, &alice, alice_tokens),
        ErrorCode::MinUnitsReached,
    );
}

#[test]
fn failed_sale_pays_every_buyer_back_once() {
    let mut world: World = World::new();
    world.open_default();
    let (alice, alice_tokens) = world.new_person(FUNDS);
    let (bob, bob_tokens) = world.new_person(FUNDS);
    world.order(1, &alice, alice_tokens, 4).unwrap();
    world.order(1, &bob, bob_tokens, 5).unwrap();

    assert_fails(
        world.refund(1, &alice, alice_tokens),
        ErrorCode::DeadlineNotReached,
    );
    world.set_time(DEADLINE);
    assert_fails(world.claim(1), ErrorCode::MinUnitsNotReached);

    let order: Pubkey = order_address(world.sale_address(1), alice.pubkey());
    let rent: u64 = world.svm.get_balance(&order).unwrap();
    let before: u64 = world.svm.get_balance(&alice.pubkey()).unwrap();
    world.refund(1, &alice, alice_tokens).unwrap();
    let after: u64 = world.svm.get_balance(&alice.pubkey()).unwrap();
    assert_eq!(after, before + rent - 5_000);
    assert_eq!(world.balance(alice_tokens), FUNDS);
    assert!(world.order_state(1, alice.pubkey()).is_none());

    // AccountNotInitialized
    assert_fails_with(world.refund(1, &alice, alice_tokens), "Custom(3012)");
    assert_fails(
        world.order(1, &alice, alice_tokens, 1),
        ErrorCode::DeadlinePassed,
    );

    // Another account of the same buyer is fine.
    let other_tokens: Pubkey = world.new_tokens(world.mint, bob.pubkey(), 0);
    world.refund(1, &bob, other_tokens).unwrap();
    assert_eq!(world.balance(other_tokens), 5 * PRICE);
    assert_eq!(world.balance(world.vault(1)), 0);
    assert_fails(world.claim(1), ErrorCode::MinUnitsNotReached);
}

#[test]
fn terms_are_checked() {
    let mut world: World = World::new();
    assert_fails(world.open(1, 0, 1, 1, DEADLINE), ErrorCode::ZeroPrice);
    assert_fails(world.open(1, 1, 0, 1, DEADLINE), ErrorCode::ZeroMinUnits);
    assert_fails(world.open(1, 1, 2, 1, DEADLINE), ErrorCode::MaxBelowMin);
    assert_fails(
        world.open(1, 1, 1, 1, START),
        ErrorCode::DeadlineNotInFuture,
    );
    world.open(1, 1, 1, 1, START + 1).unwrap();

    // The same id again would reset the sale: the address is in use.
    assert_fails_with(world.open(1, 1, 1, 1, DEADLINE), "already in use");
    world.open(2, 1, 1, 1, DEADLINE).unwrap();
}

#[test]
fn units_are_limited() {
    let mut world: World = World::new();
    world.open_default();
    let (alice, tokens) = world.new_person(FUNDS);
    assert_fails(world.order(1, &alice, tokens, 0), ErrorCode::ZeroUnits);
    assert_fails(world.order(1, &alice, tokens, 21), ErrorCode::TooManyUnits);
    world.order(1, &alice, tokens, 15).unwrap();
    assert_fails(world.order(1, &alice, tokens, 6), ErrorCode::TooManyUnits);
    assert_fails(
        world.order(1, &alice, tokens, u64::MAX),
        ErrorCode::TooManyUnits,
    );
    world.order(1, &alice, tokens, 5).unwrap();
    assert_eq!(world.sale(1).units, 20);
}

#[test]
fn prices_do_not_wrap() {
    let mut world: World = World::new();
    world.open(1, 1 << 32, 1, u64::MAX, DEADLINE).unwrap();
    let (alice, tokens) = world.new_person(1 << 32);
    // 2^32 * 2^32 would wrap to 0.
    assert_fails(
        world.order(1, &alice, tokens, 1 << 32),
        ErrorCode::AmountOverflow,
    );
    world.order(1, &alice, tokens, 1).unwrap();
    assert_fails(
        world.order(1, &alice, tokens, (1 << 32) - 1),
        ErrorCode::AmountOverflow,
    );

    // Not enough tokens: nothing is recorded.
    assert_fails_with(world.order(1, &alice, tokens, 1), "insufficient funds");
    assert_eq!(world.sale(1).units, 1);

    world.set_time(DEADLINE);
    world.claim(1).unwrap();
    assert_eq!(world.balance(world.seller_tokens), 1 << 32);
}

#[test]
fn nobody_can_block_a_sale_in_advance() {
    let mut world: World = World::new();
    let (mallory, _) = world.new_person(0);
    let (alice, tokens) = world.new_person(FUNDS);
    let sale: Pubkey = world.sale_address(1);
    let order: Pubkey = order_address(sale, alice.pubkey());
    let create_vault: Instruction =
        ata::create_associated_token_account(&mallory.pubkey(), &sale, &world.mint, &spl_token::ID);
    let fund_sale: Instruction = system_instruction::transfer(&mallory.pubkey(), &sale, 10_000_000);
    let fund_order: Instruction =
        system_instruction::transfer(&mallory.pubkey(), &order, 1_000_000);
    world
        .send_all(&[create_vault, fund_sale, fund_order], &[&mallory])
        .unwrap();

    world.open_default();
    world.order(1, &alice, tokens, 10).unwrap();
    world.set_time(DEADLINE);
    world.claim(1).unwrap();
    assert_eq!(world.balance(world.seller_tokens), 10 * PRICE);
}

#[test]
fn others_cannot_claim_or_redirect() {
    let mut world: World = World::new();
    world.open_default();
    let (alice, alice_tokens) = world.new_person(FUNDS);
    let (mallory, mallory_tokens) = world.new_person(FUNDS);
    world.order(1, &alice, alice_tokens, 10).unwrap();
    world.set_time(DEADLINE);
    let seller: Keypair = world.seller.insecure_clone();

    let mut accounts = world.claim_accounts(1);
    accounts.seller = mallory.pubkey();
    accounts.seller_tokens = mallory_tokens;
    let claim: Instruction = build(instruction::Claim {}, accounts);
    assert!(world.send(claim, &[&mallory]).is_err());

    // The seller is named, but did not sign.
    let mut claim: Instruction = build(instruction::Claim {}, world.claim_accounts(1));
    for meta in claim.accounts.iter_mut() {
        if meta.pubkey == seller.pubkey() {
            *meta = AccountMeta::new_readonly(meta.pubkey, false);
        }
    }
    // AccountNotSigner
    assert_fails_with(world.send(claim, &[&mallory]), "Custom(3010)");

    // The vault as its own destination would use up the claim for nothing.
    let mut accounts = world.claim_accounts(1);
    accounts.seller_tokens = accounts.vault;
    let claim: Instruction = build(instruction::Claim {}, accounts);
    assert!(world.send(claim, &[&seller]).is_err());

    // A different token account of the sale is not its vault.
    let false_vault: Pubkey = world.new_tokens(world.mint, world.sale_address(1), FUNDS);
    let mut accounts = world.claim_accounts(1);
    accounts.vault = false_vault;
    let claim: Instruction = build(instruction::Claim {}, accounts);
    // ConstraintAssociated
    assert_fails_with(world.send(claim, &[&seller]), "Custom(2009)");

    world.claim(1).unwrap();
}

#[test]
fn orders_are_paid_with_the_right_tokens_into_the_right_vault() {
    let mut world: World = World::new();
    world.open_default();
    world.open(2, PRICE, 10, 20, DEADLINE).unwrap();
    let (alice, alice_tokens) = world.new_person(FUNDS);
    let (mallory, mallory_tokens) = world.new_person(FUNDS);
    let order = |accounts| build(instruction::Order { units: 1 }, accounts);

    // Tokens of somebody else.
    let accounts = world.order_accounts(1, mallory.pubkey(), alice_tokens);
    // ConstraintTokenOwner
    assert_fails_with(world.send(order(accounts), &[&mallory]), "Custom(2015)");

    // Paying from the vault itself.
    let accounts = world.order_accounts(1, mallory.pubkey(), world.vault(1));
    assert!(world.send(order(accounts), &[&mallory]).is_err());

    // Worthless tokens.
    let false_mint: Pubkey = world.new_mint();
    let false_tokens: Pubkey = world.new_tokens(false_mint, mallory.pubkey(), FUNDS);
    let accounts = world.order_accounts(1, mallory.pubkey(), false_tokens);
    // ConstraintTokenMint
    assert_fails_with(world.send(order(accounts), &[&mallory]), "Custom(2014)");

    // Paying into an own account, or into another sale.
    let own_tokens: Pubkey = world.new_tokens(world.mint, mallory.pubkey(), 0);
    for vault in [own_tokens, world.vault(2)] {
        let mut accounts = world.order_accounts(1, mallory.pubkey(), mallory_tokens);
        accounts.vault = vault;
        assert_fails_with(world.send(order(accounts), &[&mallory]), "Custom(2015)");
    }

    // The order of another buyer. ConstraintSeeds
    world.order(1, &alice, alice_tokens, 1).unwrap();
    let mut accounts = world.order_accounts(1, mallory.pubkey(), mallory_tokens);
    accounts.order = order_address(world.sale_address(1), alice.pubkey());
    assert_fails_with(world.send(order(accounts), &[&mallory]), "Custom(2006)");

    // A token program that does nothing. InvalidProgramId
    let mut accounts = world.order_accounts(1, mallory.pubkey(), mallory_tokens);
    accounts.token_program = system_program::ID;
    assert_fails_with(world.send(order(accounts), &[&mallory]), "Custom(3008)");
    assert_eq!(world.sale(1).units, 1);
}

#[test]
fn refunds_cannot_be_stolen_or_mixed_up() {
    let mut world: World = World::new();
    world.open_default();
    // The second sale has a higher price and succeeds.
    world.open(2, 10 * PRICE, 1, 20, DEADLINE).unwrap();
    let (alice, alice_tokens) = world.new_person(FUNDS);
    let (mallory, mallory_tokens) = world.new_person(FUNDS);
    world.order(1, &alice, alice_tokens, 4).unwrap();
    world.order(1, &mallory, mallory_tokens, 1).unwrap();
    world.order(2, &mallory, mallory_tokens, 1).unwrap();
    world.set_time(DEADLINE);
    let refund = |accounts| build(instruction::Refund {}, accounts);

    // The order of another buyer.
    let mut accounts = world.refund_accounts(1, mallory.pubkey(), mallory_tokens);
    accounts.order = order_address(world.sale_address(1), alice.pubkey());
    assert!(world.send(refund(accounts), &[&mallory]).is_err());

    // The order of another sale.
    let mut accounts = world.refund_accounts(1, mallory.pubkey(), mallory_tokens);
    accounts.order = order_address(world.sale_address(2), mallory.pubkey());
    assert!(world.send(refund(accounts), &[&mallory]).is_err());

    // The vault of another sale.
    let mut accounts = world.refund_accounts(1, mallory.pubkey(), mallory_tokens);
    accounts.vault = world.vault(2);
    assert_fails_with(world.send(refund(accounts), &[&mallory]), "Custom(2015)");

    // Without the signature of the buyer.
    let mut unsigned: Instruction = refund(world.refund_accounts(1, alice.pubkey(), alice_tokens));
    for meta in unsigned.accounts.iter_mut() {
        if meta.pubkey == alice.pubkey() {
            meta.is_signer = false;
        }
    }
    assert_fails_with(world.send(unsigned, &[&mallory]), "Custom(3010)");

    // The vault as its own destination would close the order for nothing.
    let accounts = world.refund_accounts(1, alice.pubkey(), world.vault(1));
    assert!(world.send(refund(accounts), &[&alice]).is_err());

    // Twice in one transaction.
    let instruction: Instruction =
        refund(world.refund_accounts(1, mallory.pubkey(), mallory_tokens));
    let twice: [Instruction; 2] = [instruction.clone(), instruction];
    assert!(world.send_all(&twice, &[&mallory]).is_err());

    world.refund(1, &mallory, mallory_tokens).unwrap();
    world.refund(1, &alice, alice_tokens).unwrap();
    assert_eq!(world.balance(alice_tokens), FUNDS);
    assert_eq!(world.balance(mallory_tokens), FUNDS - 10 * PRICE);
    world.claim(2).unwrap();
    assert_eq!(world.balance(world.seller_tokens), 10 * PRICE);
}
