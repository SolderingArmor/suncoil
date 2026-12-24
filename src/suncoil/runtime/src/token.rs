//! SPL Token accounts and calls. Balances are read from the account each
//! time, so they are up to date after a transfer.

use crate::errors::{code, ensure};
use crate::accounts::{create, note_received};
use crate::values::{Buffer, Value};
use pinocchio::{
    address::Address,
    cpi::{invoke_signed, Signer},
    error::ProgramError,
    instruction::{InstructionAccount, InstructionView},
    AccountView, ProgramResult,
};

/// `TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA`
pub const PROGRAM_ID: Address = Address::new_from_array([
    6, 221, 246, 225, 215, 101, 161, 147, 217, 203, 225, 70, 206, 235, 121, 172, 28, 180, 133, 237, 95, 91, 55, 145,
    58, 140, 245, 133, 126, 255, 0, 169,
]);

/// `TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb`
pub const PROGRAM_2022_ID: Address = Address::new_from_array([
    6, 221, 246, 225, 238, 117, 143, 222, 24, 66, 93, 188, 228, 108, 205, 218, 182, 26, 252, 77, 131, 185, 13, 39,
    254, 189, 249, 40, 216, 161, 139, 252,
]);

/// `ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL`
pub const ASSOCIATED_PROGRAM_ID: Address = Address::new_from_array([
    140, 151, 37, 143, 78, 36, 137, 241, 187, 61, 16, 41, 20, 142, 13, 131, 11, 90, 19, 153, 218, 255, 16, 132, 4,
    142, 123, 216, 219, 233, 248, 89,
]);

const ACCOUNT_SIZE: usize = 165;
const ACCOUNT_STATE: usize = 108;
const MINT_SIZE: usize = 82;
const MINT_INITIALIZED: usize = 45;

// Token-2022 accounts with extensions are longer; the byte after the base
// layout then says what they are. A multisig has a length of its own.
const TYPE_OFFSET: usize = ACCOUNT_SIZE;
const TYPE_MINT: u8 = 1;
const TYPE_ACCOUNT: u8 = 2;
const MULTISIG_SIZE: usize = 355;

const TRANSFER: u8 = 3;
const MINT_TO: u8 = 7;
const BURN: u8 = 8;
const CLOSE_ACCOUNT: u8 = 9;
const TRANSFER_CHECKED: u8 = 12;
const INITIALIZE_MINT: u8 = 20;
const APPROVE: u8 = 4;
const REVOKE: u8 = 5;
const SET_AUTHORITY: u8 = 6;
const FREEZE_ACCOUNT_CALL: u8 = 10;
const THAW_ACCOUNT: u8 = 11;
const CREATE_IDEMPOTENT: u8 = 1;

/// The kinds of authority a mint has.
pub const MINT_TOKENS: u8 = 0;
pub const FREEZE_ACCOUNT: u8 = 1;

const STATE_FROZEN: u8 = 2;

// Token-2022 mints that contain their name (spl-token-metadata-interface).
const METADATA_POINTER: [u8; 2] = [39, 0]; // extension, initialize
const MINT_WITH_POINTER_SIZE: usize = 234; // base, type, and the extension with two addresses
const METADATA_BASE_SIZE: usize = 4 + 32 + 32 + 4; // type and length, two addresses, no more fields
/// `metadata` starts with this, then come the three texts.
pub const INITIALIZE_METADATA: [u8; 8] = [210, 225, 30, 162, 88, 184, 77, 141];
const UPDATE_METADATA_AUTHORITY: [u8; 8] = [215, 228, 166, 228, 84, 100, 86, 123];

#[inline(always)]
fn is_token_program(address: &Address) -> bool {
    address == &PROGRAM_ID || address == &PROGRAM_2022_ID
}

#[inline(always)]
pub fn check_2022_program(a: &AccountView) -> ProgramResult {
    ensure(a.address() == &PROGRAM_2022_ID, code::INVALID_PROGRAM_ID)
}

/// The program that a token account or mint belongs to, which gets the call.
/// An `AnyAccount` could belong to a program of an attacker, and that must not
/// be called with the signature of an authority.
#[inline(always)]
fn program_of(a: &AccountView) -> Result<Address, ProgramError> {
    let owner = a.owner();
    ensure(is_token_program(&owner), code::ACCOUNT_OWNED_BY_WRONG_PROGRAM)?;
    Ok(owner)
}

/// SPL Token or Token-2022.
#[inline(always)]
pub fn check_program(a: &AccountView) -> ProgramResult {
    ensure(is_token_program(a.address()), code::INVALID_PROGRAM_ID)
}

#[inline(always)]
pub fn check_associated_program(a: &AccountView) -> ProgramResult {
    ensure(a.address() == &ASSOCIATED_PROGRAM_ID, code::INVALID_PROGRAM_ID)
}

/// Checks that `a` is an initialized token account.
#[inline(always)]
pub fn check_account(a: &AccountView) -> ProgramResult {
    check(a, ACCOUNT_SIZE, ACCOUNT_STATE, TYPE_ACCOUNT)
}

/// Checks that `a` is an initialized mint.
#[inline(always)]
pub fn check_mint(a: &AccountView) -> ProgramResult {
    check(a, MINT_SIZE, MINT_INITIALIZED, TYPE_MINT)
}

#[inline(always)]
fn check(a: &AccountView, size: usize, initialized: usize, extended_type: u8) -> ProgramResult {
    let owner = a.owner();
    ensure(is_token_program(&owner), code::ACCOUNT_OWNED_BY_WRONG_PROGRAM)?;
    let data = a.try_borrow()?;
    let extended = owner == PROGRAM_2022_ID
        && data.len() != MULTISIG_SIZE
        && data.get(TYPE_OFFSET).is_some_and(|account_type| *account_type == extended_type);
    ensure(data.len() == size || extended, code::ACCOUNT_DID_NOT_DESERIALIZE)?;
    ensure(data[initialized] != 0, code::ACCOUNT_NOT_INITIALIZED)
}

#[inline(always)]
fn read<T: Value>(a: &AccountView, offset: usize) -> Result<T, ProgramError> {
    crate::accounts::read(a, offset as u64)
}

/// `TokenAccount.mint`
#[inline(always)]
pub fn account_mint(a: &AccountView) -> Result<Address, ProgramError> {
    read(a, 0)
}

/// `TokenAccount.owner`
#[inline(always)]
pub fn account_owner(a: &AccountView) -> Result<Address, ProgramError> {
    read(a, 32)
}

/// `TokenAccount.amount`
#[inline(always)]
pub fn account_amount(a: &AccountView) -> Result<u64, ProgramError> {
    read(a, 64)
}

/// The token program's own `Option<Address>`: a `u32` tag, then the address.
#[inline(always)]
fn optional_address(a: &AccountView, offset: usize) -> Result<Option<Address>, ProgramError> {
    let is_set = read::<u32>(a, offset)? != 0;
    if is_set { read(a, offset + 4).map(Some) } else { Ok(None) }
}

/// `TokenAccount.delegate`
#[inline(always)]
pub fn account_delegate(a: &AccountView) -> Result<Option<Address>, ProgramError> {
    optional_address(a, 72)
}

/// `TokenAccount.delegated_amount`
#[inline(always)]
pub fn account_delegated_amount(a: &AccountView) -> Result<u64, ProgramError> {
    read(a, 121)
}

/// `TokenAccount.is_frozen`
#[inline(always)]
pub fn account_is_frozen(a: &AccountView) -> Result<bool, ProgramError> {
    Ok(read::<u8>(a, ACCOUNT_STATE)? == STATE_FROZEN)
}

/// `Mint.mint_authority`
#[inline(always)]
pub fn mint_mint_authority(a: &AccountView) -> Result<Option<Address>, ProgramError> {
    optional_address(a, 0)
}

/// `Mint.freeze_authority`
#[inline(always)]
pub fn mint_freeze_authority(a: &AccountView) -> Result<Option<Address>, ProgramError> {
    optional_address(a, 46)
}

/// `Mint.supply`
#[inline(always)]
pub fn mint_supply(a: &AccountView) -> Result<u64, ProgramError> {
    read(a, 36)
}

/// `Mint.decimals`
#[inline(always)]
pub fn mint_decimals(a: &AccountView) -> Result<u8, ProgramError> {
    read(a, 44)
}

/// Calls the token program that owns `first`.
#[inline(always)]
fn call(
    data: &[u8],
    first: &AccountView,
    second: &AccountView,
    authority: &AccountView,
    signers: &[Signer],
) -> ProgramResult {
    let accounts = [
        InstructionAccount::writable(first.address()),
        InstructionAccount::writable(second.address()),
        InstructionAccount::readonly_signer(authority.address()),
    ];
    let program = program_of(first)?;
    let instruction = InstructionView { program_id: &program, accounts: &accounts, data };
    invoke_signed(&instruction, &[first, second, authority], signers)
}

#[inline(always)]
fn amount_data(tag: u8, amount: u64) -> Buffer<9> {
    Buffer::new().value(tag).value(amount)
}

/// Whether `authority` agrees to move tokens of `source`. A PDA of this
/// program has signers, and its address was compared with its seeds.
fn may_move(source: &AccountView, authority: &AccountView, signers: &[Signer]) -> Result<bool, ProgramError> {
    if !authority.is_signer() && signers.is_empty() {
        return Ok(false);
    }
    // The token program asks the delegate first, even if it is the owner. It
    // removes a delegate who has nothing left, so then the call does something.
    if account_delegate(source)?.as_ref() == Some(authority.address()) {
        return Ok(account_delegated_amount(source)? > 0);
    }
    Ok(account_owner(source)? == *authority.address())
}

/// Whether a transfer of 0 tokens is allowed, so that it needs no call. The
/// token program refuses the call if an account is frozen, and whoever may
/// freeze accounts could then stop a program from closing an empty one.
/// `false` means: make the call, which fails with the right error.
#[inline(never)]
fn is_empty_transfer(
    source: &AccountView,
    target: &AccountView,
    authority: &AccountView,
    signers: &[Signer],
) -> Result<bool, ProgramError> {
    let are_accounts = check_account(source).is_ok() && check_account(target).is_ok();
    let fit = are_accounts && source.owner() == target.owner() && account_mint(source)? == account_mint(target)?;
    Ok(fit && may_move(source, authority, signers)?)
}

/// Like `is_empty_transfer`, for burning 0 tokens.
#[inline(never)]
fn is_empty_burn(
    source: &AccountView,
    mint: &AccountView,
    authority: &AccountView,
    signers: &[Signer],
) -> Result<bool, ProgramError> {
    let fit = check_account(source).is_ok() && check_mint(mint).is_ok() && account_mint(source)? == *mint.address();
    Ok(fit && may_move(source, authority, signers)?)
}

/// `transfer_tokens(source, target, authority, amount)`
#[inline(always)]
pub fn transfer(
    source: &AccountView,
    target: &AccountView,
    authority: &AccountView,
    amount: u64,
    signers: &[Signer],
) -> ProgramResult {
    if amount == 0 && is_empty_transfer(source, target, authority, signers)? {
        return Ok(());
    }
    call(amount_data(TRANSFER, amount).as_slice(), source, target, authority, signers)
}

/// `transfer_tokens(source, target, authority, amount, mint=mint)`. Token-2022
/// mints with transfer fees require the mint.
#[inline(always)]
pub fn transfer_checked(
    source: &AccountView,
    mint: &AccountView,
    target: &AccountView,
    authority: &AccountView,
    amount: u64,
    signers: &[Signer],
) -> ProgramResult {
    if amount == 0 && account_mint(source)? == *mint.address() && is_empty_transfer(source, target, authority, signers)? {
        return Ok(());
    }
    let data = Buffer::<10>::new().value(TRANSFER_CHECKED).value(amount).value(mint_decimals(mint)?);
    let accounts = [
        InstructionAccount::writable(source.address()),
        InstructionAccount::readonly(mint.address()),
        InstructionAccount::writable(target.address()),
        InstructionAccount::readonly_signer(authority.address()),
    ];
    let program = program_of(source)?;
    let instruction = InstructionView { program_id: &program, accounts: &accounts, data: data.as_slice() };
    invoke_signed(&instruction, &[source, mint, target, authority], signers)
}

/// `mint_tokens(mint, target, authority, amount)`
#[inline(always)]
pub fn mint(
    mint: &AccountView,
    target: &AccountView,
    authority: &AccountView,
    amount: u64,
    signers: &[Signer],
) -> ProgramResult {
    call(amount_data(MINT_TO, amount).as_slice(), mint, target, authority, signers)
}

/// `burn_tokens(source, mint, authority, amount)`
#[inline(always)]
pub fn burn(
    source: &AccountView,
    mint: &AccountView,
    authority: &AccountView,
    amount: u64,
    signers: &[Signer],
) -> ProgramResult {
    if amount == 0 && is_empty_burn(source, mint, authority, signers)? {
        return Ok(());
    }
    call(amount_data(BURN, amount).as_slice(), source, mint, authority, signers)
}

/// `close_token_account(account, target, authority)`: the rent goes to `target`.
#[inline(always)]
pub fn close(
    account: &AccountView,
    target: &AccountView,
    authority: &AccountView,
    signers: &[Signer],
) -> ProgramResult {
    let (before, amount) = (target.lamports(), account.lamports());
    call(&[CLOSE_ACCOUNT], account, target, authority, signers)?;
    note_received(target, before, amount)
}

/// `freeze_tokens(account, mint, authority)`
#[inline(always)]
pub fn freeze(account: &AccountView, mint: &AccountView, authority: &AccountView, signers: &[Signer]) -> ProgramResult {
    call_reading(&[FREEZE_ACCOUNT_CALL], account, mint, authority, signers)
}

/// `thaw_tokens(account, mint, authority)`
#[inline(always)]
pub fn thaw(account: &AccountView, mint: &AccountView, authority: &AccountView, signers: &[Signer]) -> ProgramResult {
    call_reading(&[THAW_ACCOUNT], account, mint, authority, signers)
}

/// `approve_tokens(source, delegate, authority, amount)`
#[inline(always)]
pub fn approve(
    source: &AccountView,
    delegate: &AccountView,
    authority: &AccountView,
    amount: u64,
    signers: &[Signer],
) -> ProgramResult {
    call_reading(amount_data(APPROVE, amount).as_slice(), source, delegate, authority, signers)
}

/// Like `call`, where only `changed` changes.
#[inline(always)]
fn call_reading(
    data: &[u8],
    changed: &AccountView,
    other: &AccountView,
    authority: &AccountView,
    signers: &[Signer],
) -> ProgramResult {
    let accounts = [
        InstructionAccount::writable(changed.address()),
        InstructionAccount::readonly(other.address()),
        InstructionAccount::readonly_signer(authority.address()),
    ];
    let program = program_of(changed)?;
    let instruction = InstructionView { program_id: &program, accounts: &accounts, data };
    invoke_signed(&instruction, &[changed, other, authority], signers)
}

/// `revoke_tokens(source, authority)`
#[inline(always)]
pub fn revoke(source: &AccountView, authority: &AccountView, signers: &[Signer]) -> ProgramResult {
    call_one(&program_of(source)?, &[REVOKE], source, authority, signers)
}

/// `set_mint_authority(...)` and `set_freeze_authority(...)`
#[inline(always)]
pub fn set_authority(
    mint: &AccountView,
    authority: &AccountView,
    kind: u8,
    new_authority: Option<Address>,
    signers: &[Signer],
) -> ProgramResult {
    let data = Buffer::<35>::new().value(SET_AUTHORITY).value(kind).value(new_authority);
    call_one(&program_of(mint)?, data.as_slice(), mint, authority, signers)
}

/// A call that changes `account`, with the consent of `authority`.
#[inline(always)]
fn call_one(
    program: &Address,
    data: &[u8],
    account: &AccountView,
    authority: &AccountView,
    signers: &[Signer],
) -> ProgramResult {
    let accounts =
        [InstructionAccount::writable(account.address()), InstructionAccount::readonly_signer(authority.address())];
    let instruction = InstructionView { program_id: program, accounts: &accounts, data };
    invoke_signed(&instruction, &[account, authority], signers)
}

/// `create_token_account(payer, account, owner, mint)`: creates the
/// associated token account of `owner` for `mint`, if it does not exist yet.
#[inline(always)]
pub fn create_account(
    payer: &AccountView,
    account: &AccountView,
    owner: &AccountView,
    mint: &AccountView,
    system_program: &AccountView,
    token_program: &AccountView,
    token_2022_program: &AccountView,
) -> ProgramResult {
    let is_2022 = mint.owner() == PROGRAM_2022_ID;
    let token_program = if is_2022 { token_2022_program } else { token_program };
    let accounts = [
        InstructionAccount::writable_signer(payer.address()),
        InstructionAccount::writable(account.address()),
        InstructionAccount::readonly(owner.address()),
        InstructionAccount::readonly(mint.address()),
        InstructionAccount::readonly(system_program.address()),
        InstructionAccount::readonly(token_program.address()),
    ];
    let instruction =
        InstructionView { program_id: &ASSOCIATED_PROGRAM_ID, accounts: &accounts, data: &[CREATE_IDEMPOTENT] };
    invoke_signed(&instruction, &[payer, account, owner, mint, system_program, token_program], &[])
}

/// `create_mint(payer, mint, authority, decimals)`: `mint` signs, or is a
/// PDA the program signs for.
#[inline(always)]
pub fn create_mint(
    payer: &AccountView,
    mint: &AccountView,
    authority: Address,
    decimals: u8,
    freeze_authority: Option<Address>,
    token_program: &AccountView,
    signers: &[Signer],
) -> ProgramResult {
    create(payer, mint, mint.lamports(), MINT_SIZE, MINT_SIZE, token_program.address(), signers)?;
    initialize_mint(mint, authority, decimals, freeze_authority, token_program)
}

/// `create_mint(..., name=..., symbol=..., uri=...)`: a Token-2022 mint that
/// contains its metadata. The mint
/// itself is the authority until everything is set up, because it signs.
#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub fn create_mint_with_metadata(
    payer: &AccountView,
    mint: &AccountView,
    authority: Address,
    decimals: u8,
    freeze_authority: Option<Address>,
    metadata: &[u8],
    token_program: &AccountView,
    signers: &[Signer],
) -> ProgramResult {
    let full_size = MINT_WITH_POINTER_SIZE + METADATA_BASE_SIZE + metadata.len() - INITIALIZE_METADATA.len();
    let program = token_program.address();
    create(payer, mint, mint.lamports(), MINT_WITH_POINTER_SIZE, full_size, program, signers)?;

    let pointer = Buffer::<66>::new().value(METADATA_POINTER).value(authority).value(*mint.address());
    let accounts = [InstructionAccount::writable(mint.address())];
    let instruction = InstructionView { program_id: program, accounts: &accounts, data: pointer.as_slice() };
    invoke_signed(&instruction, &[mint], &[])?;
    initialize_mint(mint, *mint.address(), decimals, freeze_authority, token_program)?;

    let accounts = [
        InstructionAccount::writable(mint.address()),
        InstructionAccount::readonly(mint.address()), // who may change it
        InstructionAccount::readonly(mint.address()),
        InstructionAccount::readonly_signer(mint.address()),
    ];
    let instruction = InstructionView { program_id: program, accounts: &accounts, data: metadata };
    invoke_signed(&instruction, &[mint, mint, mint, mint], signers)?;

    let hand_over = Buffer::<40>::new().value(UPDATE_METADATA_AUTHORITY).value(authority);
    call_one(program, hand_over.as_slice(), mint, mint, signers)?;
    set_authority(mint, mint, MINT_TOKENS, Some(authority), signers)
}

#[inline(always)]
fn initialize_mint(
    mint: &AccountView,
    authority: Address,
    decimals: u8,
    freeze_authority: Option<Address>,
    token_program: &AccountView,
) -> ProgramResult {
    let data = Buffer::<67>::new().value(INITIALIZE_MINT).value(decimals).value(authority).value(freeze_authority);
    let accounts = [InstructionAccount::writable(mint.address())];
    let instruction =
        InstructionView { program_id: token_program.address(), accounts: &accounts, data: data.as_slice() };
    invoke_signed(&instruction, &[mint], &[])
}
