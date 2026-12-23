//! Runs the built program in LiteSVM: normal use, limits and misuse.

use {
    anchor_lang::{
        prelude::{Clock, Pubkey},
        solana_program::{
            instruction::Instruction, program_option::COption, program_pack::Pack, system_program,
        },
        AccountDeserialize, InstructionData, ToAccountMetas,
    },
    anchor_spl::{
        associated_token::{self, get_associated_token_address},
        token::spl_token::{
            self,
            state::{Account as TokenState, AccountState, Mint as MintState},
        },
    },
    litesvm::LiteSVM,
    p2p_loan::{error::ErrorCode as LoanError, Loan},
    solana_keypair::Keypair,
    solana_message::{Message, VersionedMessage},
    solana_signer::Signer,
    solana_transaction::versioned::VersionedTransaction,
};

const NOW: i64 = 1_800_000_000;
const COLLATERAL: u64 = 500;
const PRINCIPAL: u64 = 1_000;
const REPAYMENT: u64 = 1_100;
const DURATION: i64 = 3_600;
const START_TOKENS: u64 = 10_000;
const START_LAMPORTS: u64 = 10_000_000_000;

/// Arguments of `request`.
#[derive(Clone, Copy)]
struct Terms {
    id: u64,
    collateral: u64,
    principal: u64,
    repayment: u64,
    duration: i64,
}

const TERMS: Terms = Terms {
    id: 7,
    collateral: COLLATERAL,
    principal: PRINCIPAL,
    repayment: REPAYMENT,
    duration: DURATION,
};

/// A chain with two mints, a borrower, a lender and somebody else, all with tokens.
struct World {
    svm: LiteSVM,
    fee_payer: Keypair,
    borrower: Keypair,
    lender: Keypair,
    stranger: Keypair,
    collateral_mint: Pubkey,
    loan_mint: Pubkey,
    borrower_collateral: Pubkey,
    borrower_tokens: Pubkey,
    lender_collateral: Pubkey,
    lender_tokens: Pubkey,
    stranger_collateral: Pubkey,
    stranger_tokens: Pubkey,
}

fn custom(error: LoanError) -> u32 {
    error.into()
}

fn anchor(error: anchor_lang::error::ErrorCode) -> u32 {
    error.into()
}

impl World {
    fn new() -> Self {
        let mut svm: LiteSVM = LiteSVM::new();
        let bytes = include_bytes!(concat!(
            env!("CARGO_TARGET_TMPDIR"),
            "/../deploy/p2p_loan.so"
        ));
        svm.add_program(p2p_loan::id(), bytes).unwrap();

        let people: [Keypair; 4] = std::array::from_fn(|_| Keypair::new());
        for person in &people {
            svm.airdrop(&person.pubkey(), START_LAMPORTS).unwrap();
        }
        let [fee_payer, borrower, lender, stranger] = people;

        let mut world = World {
            svm,
            fee_payer,
            collateral_mint: Pubkey::new_unique(),
            loan_mint: Pubkey::new_unique(),
            borrower_collateral: Pubkey::default(),
            borrower_tokens: Pubkey::default(),
            lender_collateral: Pubkey::default(),
            lender_tokens: Pubkey::default(),
            stranger_collateral: Pubkey::default(),
            stranger_tokens: Pubkey::default(),
            borrower,
            lender,
            stranger,
        };
        world.set_time(NOW);

        let (collateral_mint, loan_mint) = (world.collateral_mint, world.loan_mint);
        world.add_mint(collateral_mint);
        world.add_mint(loan_mint);

        let borrower: Pubkey = world.borrower.pubkey();
        let lender: Pubkey = world.lender.pubkey();
        let stranger: Pubkey = world.stranger.pubkey();
        world.borrower_collateral = world.add_tokens(collateral_mint, borrower, START_TOKENS);
        world.borrower_tokens = world.add_tokens(loan_mint, borrower, START_TOKENS);
        world.lender_collateral = world.add_tokens(collateral_mint, lender, START_TOKENS);
        world.lender_tokens = world.add_tokens(loan_mint, lender, START_TOKENS);
        world.stranger_collateral = world.add_tokens(collateral_mint, stranger, START_TOKENS);
        world.stranger_tokens = world.add_tokens(loan_mint, stranger, START_TOKENS);
        world
    }

    fn set_time(&mut self, time: i64) {
        let mut clock: Clock = self.svm.get_sysvar::<Clock>();
        clock.unix_timestamp = time;
        self.svm.set_sysvar(&clock);
    }

    /// Writes `state` as an account of the token program.
    fn write_token_program_account<T: Pack>(&mut self, address: Pubkey, state: T) {
        let mut data: Vec<u8> = vec![0; T::LEN];
        T::pack(state, &mut data).unwrap();

        let mut account = self.svm.get_account(&self.fee_payer.pubkey()).unwrap();
        account.lamports = self.svm.minimum_balance_for_rent_exemption(T::LEN);
        account.data = data;
        account.owner = spl_token::ID;
        self.svm.set_account(address, account).unwrap();
    }

    fn add_mint(&mut self, address: Pubkey) {
        let mint = MintState {
            mint_authority: COption::None,
            supply: 1_000_000,
            decimals: 6,
            is_initialized: true,
            freeze_authority: COption::None,
        };
        self.write_token_program_account(address, mint);
    }

    fn add_tokens(&mut self, mint: Pubkey, owner: Pubkey, amount: u64) -> Pubkey {
        let address: Pubkey = Pubkey::new_unique();
        let tokens = TokenState {
            mint,
            owner,
            amount,
            state: AccountState::Initialized,
            ..TokenState::default()
        };
        self.write_token_program_account(address, tokens);
        address
    }

    fn balance(&self, address: Pubkey) -> u64 {
        let account = self.svm.get_account(&address).unwrap();
        TokenState::unpack(&account.data).unwrap().amount
    }

    fn lamports(&self, address: Pubkey) -> u64 {
        self.svm.get_balance(&address).unwrap_or(0)
    }

    fn exists(&self, address: Pubkey) -> bool {
        self.lamports(address) > 0
    }

    fn loan_address(&self) -> Pubkey {
        loan_address(self.borrower.pubkey(), TERMS.id)
    }

    fn vault_address(&self) -> Pubkey {
        get_associated_token_address(&self.loan_address(), &self.collateral_mint)
    }

    fn loan(&self) -> Loan {
        let account = self.svm.get_account(&self.loan_address()).unwrap();
        Loan::try_deserialize(&mut account.data.as_slice()).unwrap()
    }

    /// Sends one instruction. `Err` holds the number of a custom error, or 0 for any other error.
    fn send(&mut self, instruction: Instruction, signers: &[&Keypair]) -> Result<(), u32> {
        self.svm.expire_blockhash();
        let blockhash = self.svm.latest_blockhash();
        let message =
            Message::new_with_blockhash(&[instruction], Some(&self.fee_payer.pubkey()), &blockhash);
        let mut all_signers: Vec<&Keypair> = vec![&self.fee_payer];
        all_signers.extend_from_slice(signers);
        let transaction =
            VersionedTransaction::try_new(VersionedMessage::Legacy(message), &all_signers).unwrap();

        match self.svm.send_transaction(transaction) {
            Ok(_) => Ok(()),
            Err(failure) => {
                let text: String = format!("{:?}", failure.err);
                let number: Option<u32> = text
                    .split("Custom(")
                    .nth(1)
                    .and_then(|rest| rest.split(')').next())
                    .and_then(|digits| digits.parse().ok());
                Err(number.unwrap_or(0))
            }
        }
    }

    fn request_accounts(&self, id: u64) -> p2p_loan::accounts::Request {
        let loan: Pubkey = loan_address(self.borrower.pubkey(), id);
        p2p_loan::accounts::Request {
            borrower: self.borrower.pubkey(),
            collateral_mint: self.collateral_mint,
            loan_mint: self.loan_mint,
            loan,
            borrower_collateral: self.borrower_collateral,
            vault: get_associated_token_address(&loan, &self.collateral_mint),
            token_program: spl_token::ID,
            associated_token_program: associated_token::ID,
            system_program: system_program::ID,
        }
    }

    fn fund_accounts(&self) -> p2p_loan::accounts::Fund {
        p2p_loan::accounts::Fund {
            lender: self.lender.pubkey(),
            loan: self.loan_address(),
            lender_tokens: self.lender_tokens,
            borrower_tokens: self.borrower_tokens,
            token_program: spl_token::ID,
        }
    }

    fn repay_accounts(&self) -> p2p_loan::accounts::Repay {
        p2p_loan::accounts::Repay {
            borrower: self.borrower.pubkey(),
            loan: self.loan_address(),
            borrower_tokens: self.borrower_tokens,
            lender_tokens: self.lender_tokens,
            borrower_collateral: self.borrower_collateral,
            vault: self.vault_address(),
            token_program: spl_token::ID,
        }
    }

    fn claim_accounts(&self) -> p2p_loan::accounts::Claim {
        p2p_loan::accounts::Claim {
            lender: self.lender.pubkey(),
            borrower: self.borrower.pubkey(),
            loan: self.loan_address(),
            lender_collateral: self.lender_collateral,
            vault: self.vault_address(),
            token_program: spl_token::ID,
        }
    }

    fn cancel_accounts(&self) -> p2p_loan::accounts::Cancel {
        p2p_loan::accounts::Cancel {
            borrower: self.borrower.pubkey(),
            loan: self.loan_address(),
            borrower_collateral: self.borrower_collateral,
            vault: self.vault_address(),
            token_program: spl_token::ID,
        }
    }

    fn request_with(
        &mut self,
        terms: Terms,
        accounts: p2p_loan::accounts::Request,
    ) -> Result<(), u32> {
        let data = p2p_loan::instruction::Request {
            id: terms.id,
            collateral: terms.collateral,
            principal: terms.principal,
            repayment: terms.repayment,
            duration: terms.duration,
        };
        let signer: Keypair = self.borrower.insecure_clone();
        self.send(instruction(data, accounts), &[&signer])
    }

    fn request_terms(&mut self, terms: Terms) -> Result<(), u32> {
        let accounts = self.request_accounts(terms.id);
        self.request_with(terms, accounts)
    }

    fn request(&mut self) -> Result<(), u32> {
        self.request_terms(TERMS)
    }

    fn fund_with(
        &mut self,
        accounts: p2p_loan::accounts::Fund,
        signer: &Keypair,
    ) -> Result<(), u32> {
        self.send(
            instruction(p2p_loan::instruction::Fund {}, accounts),
            &[signer],
        )
    }

    fn fund(&mut self) -> Result<(), u32> {
        let signer: Keypair = self.lender.insecure_clone();
        self.fund_with(self.fund_accounts(), &signer)
    }

    fn repay_with(
        &mut self,
        accounts: p2p_loan::accounts::Repay,
        signer: &Keypair,
    ) -> Result<(), u32> {
        self.send(
            instruction(p2p_loan::instruction::Repay {}, accounts),
            &[signer],
        )
    }

    fn repay(&mut self) -> Result<(), u32> {
        let signer: Keypair = self.borrower.insecure_clone();
        self.repay_with(self.repay_accounts(), &signer)
    }

    fn claim_with(
        &mut self,
        accounts: p2p_loan::accounts::Claim,
        signer: &Keypair,
    ) -> Result<(), u32> {
        self.send(
            instruction(p2p_loan::instruction::Claim {}, accounts),
            &[signer],
        )
    }

    fn claim(&mut self) -> Result<(), u32> {
        let signer: Keypair = self.lender.insecure_clone();
        self.claim_with(self.claim_accounts(), &signer)
    }

    fn cancel_with(
        &mut self,
        accounts: p2p_loan::accounts::Cancel,
        signer: &Keypair,
    ) -> Result<(), u32> {
        self.send(
            instruction(p2p_loan::instruction::Cancel {}, accounts),
            &[signer],
        )
    }

    fn cancel(&mut self) -> Result<(), u32> {
        let signer: Keypair = self.borrower.insecure_clone();
        self.cancel_with(self.cancel_accounts(), &signer)
    }

    /// Somebody sends tokens to the vault that nobody asked for.
    fn donate_to_vault(&mut self, amount: u64) {
        let transfer: Instruction = spl_token::instruction::transfer(
            &spl_token::ID,
            &self.stranger_collateral,
            &self.vault_address(),
            &self.stranger.pubkey(),
            &[],
            amount,
        )
        .unwrap();
        let signer: Keypair = self.stranger.insecure_clone();
        self.send(transfer, &[&signer]).unwrap();
    }

    /// Checks that loan and vault are gone and the borrower has all SOL back.
    fn assert_closed(&self) {
        assert!(!self.exists(self.loan_address()));
        assert!(!self.exists(self.vault_address()));
        assert_eq!(self.lamports(self.borrower.pubkey()), START_LAMPORTS);
        assert_eq!(self.lamports(self.lender.pubkey()), START_LAMPORTS);
    }
}

fn loan_address(borrower: Pubkey, id: u64) -> Pubkey {
    let seeds: &[&[u8]] = &[b"loan", borrower.as_ref(), &id.to_le_bytes()];
    Pubkey::find_program_address(seeds, &p2p_loan::id()).0
}

fn instruction(data: impl InstructionData, accounts: impl ToAccountMetas) -> Instruction {
    Instruction::new_with_bytes(
        p2p_loan::id(),
        &data.data(),
        accounts.to_account_metas(None),
    )
}

fn requested() -> World {
    let mut world = World::new();
    world.request().unwrap();
    world
}

fn funded() -> World {
    let mut world = requested();
    world.fund().unwrap();
    world
}

#[test]
fn request_stores_the_terms_and_locks_the_collateral() {
    let world = requested();
    let loan: Loan = world.loan();

    assert_eq!(loan.borrower, world.borrower.pubkey());
    assert_eq!(loan.lender, Pubkey::default());
    assert_eq!(loan.id, TERMS.id);
    assert_eq!(loan.collateral_mint, world.collateral_mint);
    assert_eq!(loan.loan_mint, world.loan_mint);
    assert_eq!(loan.collateral, COLLATERAL);
    assert_eq!(loan.principal, PRINCIPAL);
    assert_eq!(loan.repayment, REPAYMENT);
    assert_eq!(loan.duration, DURATION);
    assert_eq!(loan.due_at, 0);
    assert_eq!(world.balance(world.vault_address()), COLLATERAL);
    assert_eq!(
        world.balance(world.borrower_collateral),
        START_TOKENS - COLLATERAL
    );
}

#[test]
fn request_checks_its_numbers() {
    let mut world = World::new();
    let not_positive: [Terms; 6] = [
        Terms { id: 0, ..TERMS },
        Terms {
            collateral: 0,
            ..TERMS
        },
        Terms {
            principal: 0,
            ..TERMS
        },
        Terms {
            principal: 0,
            repayment: 0,
            ..TERMS
        },
        Terms {
            duration: 0,
            ..TERMS
        },
        Terms {
            duration: -1,
            ..TERMS
        },
    ];
    for terms in not_positive {
        assert_eq!(
            world.request_terms(terms),
            Err(custom(LoanError::NotPositive))
        );
    }

    let too_small = Terms {
        repayment: PRINCIPAL - 1,
        ..TERMS
    };
    assert_eq!(
        world.request_terms(too_small),
        Err(custom(LoanError::RepaymentTooSmall))
    );

    let too_much = Terms {
        collateral: START_TOKENS + 1,
        ..TERMS
    };
    assert!(world.request_terms(too_much).is_err());

    let without_interest = Terms {
        repayment: PRINCIPAL,
        ..TERMS
    };
    world.request_terms(without_interest).unwrap();
}

#[test]
fn request_checks_its_accounts() {
    let mut world = World::new();

    let mut same_mint = world.request_accounts(TERMS.id);
    same_mint.loan_mint = world.collateral_mint;
    assert_eq!(
        world.request_with(TERMS, same_mint),
        Err(custom(LoanError::SameMint))
    );

    let mut not_a_mint = world.request_accounts(TERMS.id);
    not_a_mint.loan_mint = world.borrower_tokens;
    assert!(world.request_with(TERMS, not_a_mint).is_err());

    let mut other_loan = world.request_accounts(TERMS.id);
    other_loan.loan = loan_address(world.borrower.pubkey(), TERMS.id + 1);
    assert!(world.request_with(TERMS, other_loan).is_err());

    let mut other_vault = world.request_accounts(TERMS.id);
    other_vault.vault = world.add_tokens(world.collateral_mint, world.loan_address(), 0);
    assert!(world.request_with(TERMS, other_vault).is_err());

    let mut foreign_tokens = world.request_accounts(TERMS.id);
    foreign_tokens.borrower_collateral = world.stranger_collateral;
    assert!(world.request_with(TERMS, foreign_tokens).is_err());
}

#[test]
fn request_does_not_replace_a_loan() {
    let mut world = requested();
    assert!(world.request().is_err());
    world.fund().unwrap();
    assert!(world.request().is_err());
    world.request_terms(Terms { id: 8, ..TERMS }).unwrap();
}

#[test]
fn nobody_can_block_a_request_in_advance() {
    let mut world = World::new();
    let signer: Keypair = world.stranger.insecure_clone();

    // The stranger creates the vault with a token in it, and sends SOL to the loan.
    let create_vault = Instruction::new_with_bytes(
        associated_token::ID,
        &[],
        create_vault_metas(&world, signer.pubkey()),
    );
    world.send(create_vault, &[&signer]).unwrap();
    world.donate_to_vault(1);
    let loan_address: Pubkey = world.loan_address();
    world.svm.airdrop(&loan_address, 1_000_000).unwrap();

    world.request().unwrap();
    assert_eq!(world.balance(world.vault_address()), COLLATERAL + 1);

    world.cancel().unwrap();
    assert!(!world.exists(world.loan_address()));
    assert!(!world.exists(world.vault_address()));
    assert_eq!(world.balance(world.borrower_collateral), START_TOKENS + 1);
}

/// Accounts for the associated token program to create the vault, paid by `payer`.
fn create_vault_metas(
    world: &World,
    payer: Pubkey,
) -> Vec<anchor_lang::solana_program::instruction::AccountMeta> {
    use anchor_lang::solana_program::instruction::AccountMeta;
    vec![
        AccountMeta::new(payer, true),
        AccountMeta::new(world.vault_address(), false),
        AccountMeta::new_readonly(world.loan_address(), false),
        AccountMeta::new_readonly(world.collateral_mint, false),
        AccountMeta::new_readonly(system_program::ID, false),
        AccountMeta::new_readonly(spl_token::ID, false),
    ]
}

#[test]
fn fund_pays_the_borrower_once() {
    let mut world = funded();
    let loan: Loan = world.loan();

    assert_eq!(loan.lender, world.lender.pubkey());
    assert_eq!(loan.due_at, NOW + DURATION);
    assert_eq!(world.balance(world.lender_tokens), START_TOKENS - PRINCIPAL);
    assert_eq!(
        world.balance(world.borrower_tokens),
        START_TOKENS + PRINCIPAL
    );

    assert_eq!(world.fund(), Err(custom(LoanError::AlreadyFunded)));
    let mut accounts = world.fund_accounts();
    accounts.lender = world.stranger.pubkey();
    accounts.lender_tokens = world.stranger_tokens;
    let stranger: Keypair = world.stranger.insecure_clone();
    assert_eq!(
        world.fund_with(accounts, &stranger),
        Err(custom(LoanError::AlreadyFunded))
    );
    assert_eq!(world.loan().lender, world.lender.pubkey());
}

#[test]
fn fund_checks_its_accounts() {
    let mut world = requested();
    let lender: Keypair = world.lender.insecure_clone();

    let mut wrong_receiver = world.fund_accounts();
    wrong_receiver.borrower_tokens = world.stranger_tokens;
    assert_eq!(
        world.fund_with(wrong_receiver, &lender),
        Err(anchor(anchor_lang::error::ErrorCode::ConstraintTokenOwner))
    );

    let mut wrong_mint = world.fund_accounts();
    wrong_mint.lender_tokens = world.lender_collateral;
    wrong_mint.borrower_tokens = world.borrower_collateral;
    assert_eq!(
        world.fund_with(wrong_mint, &lender),
        Err(anchor(anchor_lang::error::ErrorCode::ConstraintTokenMint))
    );

    let mut foreign_tokens = world.fund_accounts();
    foreign_tokens.lender_tokens = world.stranger_tokens;
    assert!(world.fund_with(foreign_tokens, &lender).is_err());

    let mut not_a_loan = world.fund_accounts();
    not_a_loan.loan = world.stranger_tokens;
    assert!(world.fund_with(not_a_loan, &lender).is_err());
}

#[test]
fn fund_needs_a_due_time_that_exists() {
    let mut world = World::new();
    world
        .request_terms(Terms {
            duration: i64::MAX,
            ..TERMS
        })
        .unwrap();
    assert_eq!(world.fund(), Err(custom(LoanError::DueTimeOverflow)));
    world.cancel().unwrap();
    world.assert_closed();
}

#[test]
fn repay_works_until_the_due_time() {
    let mut world = funded();
    world.set_time(NOW + DURATION);
    assert_eq!(world.claim(), Err(custom(LoanError::NotOverdue)));
    world.repay().unwrap();

    world.assert_closed();
    let interest: u64 = REPAYMENT - PRINCIPAL;
    assert_eq!(world.balance(world.lender_tokens), START_TOKENS + interest);
    assert_eq!(
        world.balance(world.borrower_tokens),
        START_TOKENS - interest
    );
    assert_eq!(world.balance(world.borrower_collateral), START_TOKENS);

    assert!(world.repay().is_err());
    world.set_time(NOW + DURATION + 1);
    assert!(world.claim().is_err());
}

#[test]
fn claim_works_after_the_due_time() {
    let mut world = funded();
    world.set_time(NOW + DURATION + 1);
    assert_eq!(world.repay(), Err(custom(LoanError::Overdue)));
    world.claim().unwrap();

    world.assert_closed();
    assert_eq!(
        world.balance(world.lender_collateral),
        START_TOKENS + COLLATERAL
    );
    assert_eq!(world.balance(world.lender_tokens), START_TOKENS - PRINCIPAL);
    assert!(world.claim().is_err());

    // The same id is free again, and starts from nothing.
    world.request().unwrap();
    assert_eq!(world.loan().lender, Pubkey::default());
    assert_eq!(world.loan().due_at, 0);
}

#[test]
fn repay_checks_its_accounts() {
    let mut world = funded();
    let borrower: Keypair = world.borrower.insecure_clone();
    let stranger: Keypair = world.stranger.insecure_clone();

    let mut as_stranger = world.repay_accounts();
    as_stranger.borrower = stranger.pubkey();
    as_stranger.borrower_tokens = world.stranger_tokens;
    as_stranger.borrower_collateral = world.stranger_collateral;
    assert_eq!(
        world.repay_with(as_stranger, &stranger),
        Err(custom(LoanError::NotBorrower))
    );

    let mut to_himself = world.repay_accounts();
    to_himself.lender_tokens = world.add_tokens(world.loan_mint, borrower.pubkey(), 0);
    assert_eq!(
        world.repay_with(to_himself, &borrower),
        Err(anchor(anchor_lang::error::ErrorCode::ConstraintTokenOwner))
    );

    let mut worthless = world.repay_accounts();
    let other_mint: Pubkey = Pubkey::new_unique();
    world.add_mint(other_mint);
    worthless.borrower_tokens = world.add_tokens(other_mint, borrower.pubkey(), REPAYMENT);
    worthless.lender_tokens = world.add_tokens(other_mint, world.lender.pubkey(), 0);
    assert_eq!(
        world.repay_with(worthless, &borrower),
        Err(anchor(anchor_lang::error::ErrorCode::ConstraintTokenMint))
    );

    let mut fake_vault = world.repay_accounts();
    fake_vault.vault = world.add_tokens(world.collateral_mint, world.loan_address(), 0);
    assert_eq!(
        world.repay_with(fake_vault, &borrower),
        Err(custom(LoanError::WrongVault))
    );

    // Any token account of the lender is fine.
    let mut other_account = world.repay_accounts();
    other_account.lender_tokens = world.add_tokens(world.loan_mint, world.lender.pubkey(), 0);
    let receiver: Pubkey = other_account.lender_tokens;
    world.repay_with(other_account, &borrower).unwrap();
    assert_eq!(world.balance(receiver), REPAYMENT);
}

#[test]
fn repay_needs_the_whole_repayment() {
    let mut world = funded();
    let mut poor = world.repay_accounts();
    poor.borrower_tokens =
        world.add_tokens(world.loan_mint, world.borrower.pubkey(), REPAYMENT - 1);
    let borrower: Keypair = world.borrower.insecure_clone();
    assert!(world.repay_with(poor, &borrower).is_err());
    assert_eq!(world.balance(world.vault_address()), COLLATERAL);
}

#[test]
fn claim_checks_its_accounts() {
    let mut world = funded();
    world.set_time(NOW + DURATION + 1);
    let lender: Keypair = world.lender.insecure_clone();
    let stranger: Keypair = world.stranger.insecure_clone();

    let mut as_stranger = world.claim_accounts();
    as_stranger.lender = stranger.pubkey();
    as_stranger.lender_collateral = world.stranger_collateral;
    assert_eq!(
        world.claim_with(as_stranger, &stranger),
        Err(custom(LoanError::NotLender))
    );

    let mut storage_to_lender = world.claim_accounts();
    storage_to_lender.borrower = lender.pubkey();
    assert_eq!(
        world.claim_with(storage_to_lender, &lender),
        Err(custom(LoanError::NotBorrower))
    );

    let mut fake_vault = world.claim_accounts();
    fake_vault.vault = world.add_tokens(world.collateral_mint, world.loan_address(), 0);
    assert_eq!(
        world.claim_with(fake_vault, &lender),
        Err(custom(LoanError::WrongVault))
    );
}

#[test]
fn an_unfunded_loan_can_only_be_cancelled() {
    let mut world = requested();
    // Tokens that belong to the address of all zeros, like the lender of an unfunded loan.
    let mut accounts = world.repay_accounts();
    accounts.lender_tokens = world.add_tokens(world.loan_mint, Pubkey::default(), 0);
    let borrower: Keypair = world.borrower.insecure_clone();
    assert_eq!(
        world.repay_with(accounts, &borrower),
        Err(custom(LoanError::NotFunded))
    );
    assert_eq!(world.claim(), Err(custom(LoanError::NotLender)));

    let mut as_stranger = world.cancel_accounts();
    as_stranger.borrower = world.stranger.pubkey();
    as_stranger.borrower_collateral = world.stranger_collateral;
    let stranger: Keypair = world.stranger.insecure_clone();
    assert_eq!(
        world.cancel_with(as_stranger, &stranger),
        Err(custom(LoanError::NotBorrower))
    );

    let mut fake_vault = world.cancel_accounts();
    fake_vault.vault = world.add_tokens(world.collateral_mint, world.loan_address(), 0);
    assert_eq!(
        world.cancel_with(fake_vault, &borrower),
        Err(custom(LoanError::WrongVault))
    );

    world.cancel().unwrap();
    world.assert_closed();
    assert_eq!(world.balance(world.borrower_collateral), START_TOKENS);
    assert!(world.fund().is_err());
}

#[test]
fn a_funded_loan_cannot_be_cancelled() {
    let mut world = funded();
    assert_eq!(world.cancel(), Err(custom(LoanError::AlreadyFunded)));
    world.set_time(NOW + DURATION + 1);
    assert_eq!(world.cancel(), Err(custom(LoanError::AlreadyFunded)));
}

#[test]
fn every_instruction_needs_its_signature() {
    let mut world = funded();
    let mut repay = instruction(p2p_loan::instruction::Repay {}, world.repay_accounts());
    repay.accounts[0].is_signer = false;
    assert!(world.send(repay, &[]).is_err());

    world.set_time(NOW + DURATION + 1);
    let mut claim = instruction(p2p_loan::instruction::Claim {}, world.claim_accounts());
    claim.accounts[0].is_signer = false;
    assert!(world.send(claim, &[]).is_err());

    let mut world = requested();
    let mut fund = instruction(p2p_loan::instruction::Fund {}, world.fund_accounts());
    fund.accounts[0].is_signer = false;
    assert!(world.send(fund, &[]).is_err());

    let mut cancel = instruction(p2p_loan::instruction::Cancel {}, world.cancel_accounts());
    cancel.accounts[0].is_signer = false;
    assert!(world.send(cancel, &[]).is_err());
}

#[test]
fn tokens_sent_to_the_vault_block_nothing() {
    let mut world = funded();
    world.donate_to_vault(3);
    world.repay().unwrap();
    world.assert_closed();
    assert_eq!(world.balance(world.borrower_collateral), START_TOKENS + 3);

    let mut world = funded();
    world.donate_to_vault(3);
    world.set_time(NOW + DURATION + 1);
    world.claim().unwrap();
    world.assert_closed();
    assert_eq!(
        world.balance(world.lender_collateral),
        START_TOKENS + COLLATERAL + 3
    );
}

#[test]
fn a_borrower_cannot_block_the_claim_with_the_own_account() {
    // Without any SOL the account of the borrower does not exist.
    let mut world = funded();
    let borrower: Pubkey = world.borrower.pubkey();
    let mut account = world.svm.get_account(&borrower).unwrap();
    account.lamports = 0;
    world.svm.set_account(borrower, account).unwrap();
    world.set_time(NOW + DURATION + 1);
    world.claim().unwrap();
    assert!(world.exists(borrower));

    // The borrower has turned the own address into a program.
    let mut world = funded();
    let borrower: Pubkey = world.borrower.pubkey();
    let program = world.svm.get_account(&p2p_loan::id()).unwrap();
    assert!(program.executable);
    let lamports_before: u64 = program.lamports;
    let storage: u64 = world.lamports(world.loan_address()) + world.lamports(world.vault_address());
    world.svm.set_account(borrower, program).unwrap();
    world.set_time(NOW + DURATION + 1);
    world.claim().unwrap();
    assert!(!world.exists(world.loan_address()));
    assert!(!world.exists(world.vault_address()));
    assert_eq!(world.lamports(borrower), lamports_before + storage);
}

#[test]
fn loans_do_not_touch_each_other() {
    let mut world = funded();
    world.request_terms(Terms { id: 8, ..TERMS }).unwrap();
    let other_loan: Pubkey = loan_address(world.borrower.pubkey(), 8);
    let other_vault: Pubkey = get_associated_token_address(&other_loan, &world.collateral_mint);

    let mut mixed = world.repay_accounts();
    mixed.vault = other_vault;
    let borrower: Keypair = world.borrower.insecure_clone();
    assert_eq!(
        world.repay_with(mixed, &borrower),
        Err(custom(LoanError::WrongVault))
    );

    world.repay().unwrap();
    assert_eq!(world.balance(other_vault), COLLATERAL);
}
