//! Runs the built program in LiteSVM. Run `./build` first.
use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{
            instruction::Instruction, program_option::COption, program_pack::Pack, system_program,
        },
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    anchor_spl::{
        associated_token::{
            self, get_associated_token_address,
            spl_associated_token_account::instruction::create_associated_token_account,
        },
        token::{
            self,
            spl_token::{
                self,
                state::{Account as TokenState, AccountState, Mint as MintState},
            },
        },
    },
    dutch_sale::state::Sale,
    litesvm::LiteSVM,
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const SOL: u64 = 1_000_000_000;
const FEE: u64 = 5_000;
const START: i64 = 1_000_000;
const END: i64 = START + 1_000;
const ID: u64 = 7;
const AMOUNT: u64 = 10_000_000;

struct World {
    svm: LiteSVM,
    seller: Keypair,
    buyer: Keypair,
    mint: Pubkey,
    seller_tokens: Pubkey,
    buyer_tokens: Pubkey,
}

fn sale_address(seller: &Pubkey, id: u64) -> Pubkey {
    let seeds: &[&[u8]] = &[b"sale", seller.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(seeds, &dutch_sale::ID).0
}

/// Terms of a sale with useful defaults.
#[derive(Clone, Copy)]
struct Terms {
    amount: u64,
    start_price: u64,
    end_price: u64,
    start_time: i64,
    end_time: i64,
}

const TERMS: Terms = Terms {
    amount: AMOUNT,
    start_price: 2_000_000,
    end_price: 1_000_000,
    start_time: START,
    end_time: END,
};

impl World {
    fn new() -> Self {
        Self::with_supply(AMOUNT * 2)
    }

    fn with_supply(supply: u64) -> Self {
        let mut svm = LiteSVM::new();
        let bytes = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/dutch_sale.so"
        ));
        svm.add_program(dutch_sale::ID, bytes).unwrap();

        let seller = Keypair::new();
        let buyer = Keypair::new();
        svm.airdrop(&seller.pubkey(), 100 * SOL).unwrap();
        svm.airdrop(&buyer.pubkey(), 100 * SOL).unwrap();

        let mut world = World {
            svm,
            mint: Pubkey::new_unique(),
            seller_tokens: Pubkey::default(),
            buyer_tokens: Pubkey::default(),
            seller,
            buyer,
        };
        world.add_mint(world.mint);
        world.seller_tokens = world.add_tokens(world.mint, world.seller.pubkey(), supply);
        world.buyer_tokens = world.add_tokens(world.mint, world.buyer.pubkey(), 0);
        world.set_time(START);
        world
    }

    fn put<T: Pack>(&mut self, address: Pubkey, state: T) {
        let mut data: Vec<u8> = vec![0; T::LEN];
        T::pack(state, &mut data).unwrap();
        let lamports = self.svm.minimum_balance_for_rent_exemption(T::LEN);

        // An existing account gives the type without a further dependency.
        let mut account = self.svm.get_account(&self.seller.pubkey()).unwrap();
        account.lamports = lamports;
        account.data = data;
        account.owner = token::ID;
        self.svm.set_account(address, account).unwrap();
    }

    fn add_mint(&mut self, address: Pubkey) {
        let state = MintState {
            mint_authority: COption::None,
            supply: u64::MAX,
            decimals: 6,
            is_initialized: true,
            freeze_authority: COption::None,
        };
        self.put(address, state);
    }

    fn add_tokens(&mut self, mint: Pubkey, owner: Pubkey, amount: u64) -> Pubkey {
        let address = Pubkey::new_unique();
        let state = TokenState {
            mint,
            owner,
            amount,
            state: AccountState::Initialized,
            ..TokenState::default()
        };
        self.put(address, state);
        address
    }

    fn set_time(&mut self, now: i64) {
        let mut clock: Clock = self.svm.get_sysvar();
        clock.unix_timestamp = now;
        self.svm.set_sysvar(&clock);
    }

    fn tokens(&self, address: &Pubkey) -> u64 {
        let account = self.svm.get_account(address).unwrap();
        TokenState::unpack(&account.data).unwrap().amount
    }

    fn lamports(&self, address: &Pubkey) -> u64 {
        self.svm.get_balance(address).unwrap_or(0)
    }

    fn sale(&self) -> Pubkey {
        sale_address(&self.seller.pubkey(), ID)
    }

    fn vault(&self) -> Pubkey {
        get_associated_token_address(&self.sale(), &self.mint)
    }

    fn sale_state(&self) -> Sale {
        let account = self.svm.get_account(&self.sale()).unwrap();
        Sale::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    /// Sends one instruction; the error contains the logs.
    fn send(&mut self, instruction: Instruction, signer: &Keypair) -> Result<(), String> {
        self.svm.expire_blockhash();
        let blockhash = self.svm.latest_blockhash();
        let message =
            Message::new_with_blockhash(&[instruction], Some(&signer.pubkey()), &blockhash);
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), &[signer]).unwrap();

        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => Err(format!("{:?} {:?}", failure.err, failure.meta.logs)),
        }
    }

    fn open_accounts(&self) -> dutch_sale::accounts::Open {
        dutch_sale::accounts::Open {
            seller: self.seller.pubkey(),
            mint: self.mint,
            sale: self.sale(),
            seller_tokens: self.seller_tokens,
            vault: self.vault(),
            token_program: token::ID,
            associated_token_program: associated_token::ID,
            system_program: system_program::ID,
        }
    }

    fn open_with(
        &mut self,
        accounts: dutch_sale::accounts::Open,
        terms: Terms,
    ) -> Result<(), String> {
        let data = dutch_sale::instruction::Open {
            id: ID,
            amount: terms.amount,
            start_price: terms.start_price,
            end_price: terms.end_price,
            start_time: terms.start_time,
            end_time: terms.end_time,
        }
        .data();
        let instruction =
            Instruction::new_with_bytes(dutch_sale::ID, &data, accounts.to_account_metas(None));
        let seller = self.seller.insecure_clone();
        self.send(instruction, &seller)
    }

    fn open(&mut self, terms: Terms) -> Result<(), String> {
        self.open_with(self.open_accounts(), terms)
    }

    fn buy_accounts(&self) -> dutch_sale::accounts::Buy {
        dutch_sale::accounts::Buy {
            buyer: self.buyer.pubkey(),
            seller: self.seller.pubkey(),
            sale: self.sale(),
            buyer_tokens: self.buyer_tokens,
            vault: self.vault(),
            token_program: token::ID,
            system_program: system_program::ID,
        }
    }

    fn buy_with(
        &mut self,
        accounts: dutch_sale::accounts::Buy,
        signer: &Keypair,
        amount: u64,
        max_cost: u64,
    ) -> Result<(), String> {
        let data = dutch_sale::instruction::Buy { amount, max_cost }.data();
        let instruction =
            Instruction::new_with_bytes(dutch_sale::ID, &data, accounts.to_account_metas(None));
        self.send(instruction, signer)
    }

    fn buy(&mut self, amount: u64, max_cost: u64) -> Result<(), String> {
        let buyer = self.buyer.insecure_clone();
        self.buy_with(self.buy_accounts(), &buyer, amount, max_cost)
    }

    fn cancel_accounts(&self) -> dutch_sale::accounts::Cancel {
        dutch_sale::accounts::Cancel {
            seller: self.seller.pubkey(),
            sale: self.sale(),
            seller_tokens: self.seller_tokens,
            vault: self.vault(),
            token_program: token::ID,
        }
    }

    fn cancel_with(
        &mut self,
        accounts: dutch_sale::accounts::Cancel,
        signer: &Keypair,
    ) -> Result<(), String> {
        let data = dutch_sale::instruction::Cancel {}.data();
        let instruction =
            Instruction::new_with_bytes(dutch_sale::ID, &data, accounts.to_account_metas(None));
        self.send(instruction, signer)
    }

    fn cancel(&mut self) -> Result<(), String> {
        let seller = self.seller.insecure_clone();
        self.cancel_with(self.cancel_accounts(), &seller)
    }
}

/// Checks that a call failed for the expected reason.
#[track_caller]
fn assert_fails(result: Result<(), String>, reason: &str) {
    let error = result.expect_err("the call should fail");
    assert!(error.contains(reason), "expected {reason} in {error}");
}

#[test]
fn whole_life_of_a_sale() {
    let mut world = World::new();
    let seller = world.seller.pubkey();
    let buyer = world.buyer.pubkey();
    let seller_before = world.lamports(&seller);

    world.open(TERMS).unwrap();
    let sale = world.sale_state();
    assert_eq!(sale.seller, seller);
    assert_eq!(sale.id, ID);
    assert_eq!(sale.mint, world.mint);
    assert_eq!((sale.start_price, sale.end_price), (2_000_000, 1_000_000));
    assert_eq!((sale.start_time, sale.end_time), (START, END));
    assert_eq!(sale.remaining, AMOUNT);
    assert_eq!(world.tokens(&world.vault()), AMOUNT);
    assert_eq!(world.tokens(&world.seller_tokens), AMOUNT);

    // 3 base units at 1,750,000 cost 5.25 lamports, so 6.
    world.set_time(START + 250);
    let seller_open = world.lamports(&seller);
    let buyer_before = world.lamports(&buyer);
    assert_fails(world.buy(3, 5), "CostTooHigh");
    world.buy(3, 6).unwrap();
    assert_eq!(world.lamports(&seller), seller_open + 6);
    assert_eq!(world.lamports(&buyer), buyer_before - 6 - 2 * FEE);
    assert_eq!(world.tokens(&world.buyer_tokens), 3);
    assert_eq!(world.sale_state().remaining, AMOUNT - 3);

    // Long after the end the price stays, and everything can be bought.
    world.set_time(END + 1_000_000);
    assert_fails(world.buy(AMOUNT - 2, u64::MAX), "NotEnoughTokens");
    world.buy(AMOUNT - 3, AMOUNT - 3).unwrap();
    assert_eq!(world.sale_state().remaining, 0);
    assert_fails(world.buy(1, u64::MAX), "NotEnoughTokens");

    // The sold out sale gives all rent back.
    world.cancel().unwrap();
    assert_eq!(world.lamports(&world.sale()), 0);
    assert_eq!(world.lamports(&world.vault()), 0);
    let earned = 6 + AMOUNT - 3;
    assert_eq!(world.lamports(&seller), seller_before + earned - 2 * FEE);
}

#[test]
fn open_rejects_bad_terms() {
    let mut world = World::new();
    let cases: [(Terms, &str); 7] = [
        (Terms { amount: 0, ..TERMS }, "ZeroAmount"),
        (Terms { end_price: 0, ..TERMS }, "InvalidPrices"),
        (Terms { start_price: 0, end_price: 0, ..TERMS }, "InvalidPrices"),
        (Terms { end_price: 2_000_001, ..TERMS }, "InvalidPrices"),
        (Terms { end_time: START, ..TERMS }, "InvalidTimes"),
        (Terms { end_time: START - 1, ..TERMS }, "InvalidTimes"),
        (Terms { amount: AMOUNT * 2 + 1, ..TERMS }, "insufficient funds"),
    ];

    for (terms, reason) in cases {
        assert_fails(world.open(terms), reason);
    }

    // Equal prices are allowed; the same id cannot be used twice.
    world.open(Terms { end_price: 2_000_000, ..TERMS }).unwrap();
    assert_fails(world.open(TERMS), "already in use");
}

#[test]
fn open_rejects_foreign_accounts() {
    let mut world = World::new();
    let buyer = world.buyer.pubkey();

    let mut accounts = world.open_accounts();
    accounts.seller_tokens = world.add_tokens(world.mint, buyer, AMOUNT);
    assert_fails(world.open_with(accounts, TERMS), "owner does not match");

    let other_mint = Pubkey::new_unique();
    world.add_mint(other_mint);
    let mut accounts = world.open_accounts();
    accounts.seller_tokens = world.add_tokens(other_mint, world.seller.pubkey(), AMOUNT);
    assert_fails(world.open_with(accounts, TERMS), "ConstraintTokenMint");

    let mut accounts = world.open_accounts();
    accounts.vault = world.add_tokens(world.mint, world.sale(), 0);
    assert!(world.open_with(accounts, TERMS).is_err());

    let mut accounts = world.open_accounts();
    accounts.sale = sale_address(&buyer, ID);
    accounts.vault = get_associated_token_address(&accounts.sale, &world.mint);
    assert_fails(world.open_with(accounts, TERMS), "ConstraintSeeds");
}

#[test]
fn accounts_made_in_advance_and_gifts_block_nothing() {
    let mut world = World::new();
    let buyer = world.buyer.insecure_clone();
    let (sale, vault) = (world.sale(), world.vault());

    // A stranger creates the vault, puts tokens in it and funds the sale address.
    let create =
        create_associated_token_account(&buyer.pubkey(), &sale, &world.mint, &token::ID);
    world.send(create, &buyer).unwrap();
    world.svm.airdrop(&sale, SOL).unwrap();
    let gift_tokens = world.add_tokens(world.mint, buyer.pubkey(), 5);
    let gift = spl_token::instruction::transfer(
        &token::ID,
        &gift_tokens,
        &vault,
        &buyer.pubkey(),
        &[],
        5,
    )
    .unwrap();
    world.send(gift, &buyer).unwrap();

    world.open(TERMS).unwrap();
    assert_eq!(world.sale_state().remaining, AMOUNT);
    assert_fails(world.buy(AMOUNT + 1, u64::MAX), "NotEnoughTokens");
    world.buy(4, 8).unwrap();

    world.cancel().unwrap();
    assert_eq!(world.tokens(&world.seller_tokens), AMOUNT * 2 - 4 + 5);
    assert_eq!(world.lamports(&sale), 0);
    assert_eq!(world.lamports(&vault), 0);
}

#[test]
fn buy_checks_time_and_amount() {
    let mut world = World::new();
    world.open(TERMS).unwrap();

    world.set_time(START - 1);
    assert_fails(world.buy(1, u64::MAX), "NotStarted");
    world.set_time(START);
    assert_fails(world.buy(0, u64::MAX), "ZeroAmount");
    assert_fails(world.buy(1, 1), "CostTooHigh");
    world.buy(1, 2).unwrap();
}

#[test]
fn buy_rejects_wrong_accounts() {
    let mut world = World::new();
    world.open(TERMS).unwrap();
    let buyer = world.buyer.insecure_clone();

    // Paying oneself instead of the seller.
    let mut accounts = world.buy_accounts();
    accounts.seller = buyer.pubkey();
    assert_fails(world.buy_with(accounts, &buyer, 1, 2), "ConstraintHasOne");

    // Paying for tokens that never leave the vault.
    let mut accounts = world.buy_accounts();
    accounts.buyer_tokens = world.vault();
    assert_fails(
        world.buy_with(accounts, &buyer, 1, 2),
        "ConstraintDuplicateMutableAccount",
    );

    // Another token account that belongs to the sale.
    let mut accounts = world.buy_accounts();
    accounts.vault = world.add_tokens(world.mint, world.sale(), AMOUNT);
    assert_fails(world.buy_with(accounts, &buyer, 1, 2), "WrongVault");

    // Tokens of another mint.
    let other_mint = Pubkey::new_unique();
    world.add_mint(other_mint);
    let mut accounts = world.buy_accounts();
    accounts.buyer_tokens = world.add_tokens(other_mint, buyer.pubkey(), 0);
    assert_fails(world.buy_with(accounts, &buyer, 1, 2), "ConstraintTokenMint");

    // A fake sale that the program does not own.
    let fake = Pubkey::new_unique();
    let mut account = world.svm.get_account(&world.sale()).unwrap();
    account.owner = system_program::ID;
    world.svm.set_account(fake, account).unwrap();
    let mut accounts = world.buy_accounts();
    accounts.sale = fake;
    assert_fails(world.buy_with(accounts, &buyer, 1, 2), "AccountOwnedByWrongProgram");

    // A buyer who does not sign.
    let mut metas = world.buy_accounts().to_account_metas(None);
    metas[0].is_signer = false;
    let data = dutch_sale::instruction::Buy { amount: 1, max_cost: 2 }.data();
    let instruction = Instruction::new_with_bytes(dutch_sale::ID, &data, metas);
    let seller = world.seller.insecure_clone();
    assert_fails(world.send(instruction, &seller), "AccountNotSigner");

    assert_eq!(world.tokens(&world.vault()), AMOUNT);
}

#[test]
fn buy_without_enough_lamports_changes_nothing() {
    let mut world = World::new();
    world.open(Terms { start_price: 100_000 * SOL, ..TERMS }).unwrap();

    assert_fails(world.buy(AMOUNT, u64::MAX), "insufficient lamports");
    assert_eq!(world.sale_state().remaining, AMOUNT);
    assert_eq!(world.tokens(&world.buyer_tokens), 0);
}

#[test]
fn seller_can_buy_from_the_own_sale() {
    let mut world = World::new();
    world.open(TERMS).unwrap();
    let seller = world.seller.insecure_clone();
    let before = world.lamports(&seller.pubkey());

    let mut accounts = world.buy_accounts();
    accounts.buyer = seller.pubkey();
    accounts.buyer_tokens = world.seller_tokens;
    world.buy_with(accounts, &seller, 100, 200).unwrap();

    assert_eq!(world.lamports(&seller.pubkey()), before - FEE);
    assert_eq!(world.sale_state().remaining, AMOUNT - 100);
}

#[test]
fn extreme_values() {
    let mut world = World::with_supply(u64::MAX);
    let terms = Terms {
        amount: u64::MAX,
        start_price: u64::MAX,
        end_price: 1,
        start_time: i64::MIN,
        end_time: i64::MAX,
    };
    world.open(terms).unwrap();

    world.set_time(i64::MIN);
    assert_fails(world.buy(u64::MAX, u64::MAX), "CostOverflow");

    world.set_time(i64::MAX);
    let cost = u64::MAX / 1_000_000 + 1;
    world.svm.airdrop(&world.buyer.pubkey(), cost).unwrap();
    assert_fails(world.buy(u64::MAX, cost - 1), "CostTooHigh");
    world.buy(u64::MAX, cost).unwrap();
    assert_eq!(world.tokens(&world.buyer_tokens), u64::MAX);
}

#[test]
fn only_the_seller_cancels() {
    let mut world = World::new();
    world.open(TERMS).unwrap();
    let buyer = world.buyer.insecure_clone();
    let seller = world.seller.insecure_clone();

    let mut accounts = world.cancel_accounts();
    accounts.seller = buyer.pubkey();
    accounts.seller_tokens = world.buyer_tokens;
    assert_fails(world.cancel_with(accounts, &buyer), "ConstraintHasOne");

    let mut metas = world.cancel_accounts().to_account_metas(None);
    metas[0].is_signer = false;
    let data = dutch_sale::instruction::Cancel {}.data();
    let instruction = Instruction::new_with_bytes(dutch_sale::ID, &data, metas);
    assert_fails(world.send(instruction, &buyer), "AccountNotSigner");

    // An empty account of the sale instead of the vault would strand the tokens.
    let mut accounts = world.cancel_accounts();
    accounts.vault = world.add_tokens(world.mint, world.sale(), 0);
    assert_fails(world.cancel_with(accounts, &seller), "WrongVault");

    let mut accounts = world.cancel_accounts();
    accounts.seller_tokens = world.vault();
    assert_fails(
        world.cancel_with(accounts, &seller),
        "ConstraintDuplicateMutableAccount",
    );
}

#[test]
fn cancel_before_the_start_and_open_again() {
    let mut world = World::new();
    let seller = world.seller.pubkey();
    let before = world.lamports(&seller);
    world.set_time(START - 100);

    world.open(TERMS).unwrap();
    world.cancel().unwrap();
    assert_eq!(world.tokens(&world.seller_tokens), AMOUNT * 2);
    assert_eq!(world.lamports(&seller), before - 2 * FEE);
    assert_fails(world.cancel(), "AccountNotInitialized");
    assert_fails(world.buy(1, u64::MAX), "AccountNotInitialized");

    world.open(TERMS).unwrap();
    assert_eq!(world.sale_state().remaining, AMOUNT);
}
