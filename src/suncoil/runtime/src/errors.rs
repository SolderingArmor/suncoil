//! Error codes, and log lines that say where a failure happened.
//!
//! Codes follow Anchor (`anchor-lang` `ErrorCode`), so existing clients and
//! explorers decode them. Arithmetic errors use Solana's built-in
//! `ArithmeticOverflow`, which keeps them apart from user codes (6000 and up).

use crate::log::Line;
use pinocchio::{error::ProgramError, ProgramResult};

/// Anchor error codes used by generated programs.
pub mod code {
    pub const INSTRUCTION_FALLBACK_NOT_FOUND: u32 = 101;
    pub const INSTRUCTION_DID_NOT_DESERIALIZE: u32 = 102;
    pub const CONSTRAINT_MUT: u32 = 2000;
    pub const CONSTRAINT_SIGNER: u32 = 2002;
    pub const CONSTRAINT_RENT_EXEMPT: u32 = 2005;
    pub const CONSTRAINT_SEEDS: u32 = 2006;
    pub const CONSTRAINT_CLOSE: u32 = 2011;
    pub const CONSTRAINT_ADDRESS: u32 = 2012;
    pub const CONSTRAINT_DUPLICATE_MUTABLE_ACCOUNT: u32 = 2040;
    pub const ACCOUNT_DISCRIMINATOR_MISMATCH: u32 = 3002;
    pub const ACCOUNT_DID_NOT_DESERIALIZE: u32 = 3003;
    pub const ACCOUNT_NOT_ENOUGH_KEYS: u32 = 3005;
    pub const ACCOUNT_OWNED_BY_WRONG_PROGRAM: u32 = 3007;
    pub const INVALID_PROGRAM_ID: u32 = 3008;
    pub const ACCOUNT_NOT_SYSTEM_OWNED: u32 = 3011;
    pub const ACCOUNT_NOT_INITIALIZED: u32 = 3012;
    pub const INVALID_NUMERIC_CONVERSION: u32 = 4102;
    // Suncoil's own codes, in a range that Anchor does not use.
    pub const INDEX_OUT_OF_RANGE: u32 = 5900;
    pub const VALUE_IS_NONE: u32 = 5901;
    pub const LIST_IS_FULL: u32 = 5902;
    pub const LIST_IS_EMPTY: u32 = 5903;
    pub const OUTSIDE_ACCOUNT_DATA: u32 = 5904;
    pub const NO_RETURNED_VALUE: u32 = 5905;
    pub const OUT_OF_MEMORY: u32 = 5906;
    pub const TEXT_IS_FULL: u32 = 5907;
    pub const NOT_IN_LIST: u32 = 5908;
    pub const INVALID_TEXT: u32 = 5909;
    pub const UNSUPPORTED_LETTER: u32 = 5910;
    pub const EMPTY_SEPARATOR: u32 = 5911;
    pub const NOT_A_CHARACTER: u32 = 5912;
    pub const KEY_IS_MISSING: u32 = 5913;
    pub const DICT_IS_FULL: u32 = 5914;
    pub const DICT_IS_EMPTY: u32 = 5915;
    pub const DICT_CHANGED_IN_LOOP: u32 = 5916;
    pub const NOT_A_NUMBER: u32 = 5917;
    pub const NOT_ASCII: u32 = 5918;
}

#[inline(always)]
pub fn err(code: u32) -> ProgramError {
    ProgramError::Custom(code)
}

/// Fails with `code` if `condition` is false.
#[inline(always)]
pub fn ensure(condition: bool, code: u32) -> ProgramResult {
    if condition {
        Ok(())
    } else {
        Err(err(code))
    }
}

/// `require(condition, "message")`. `message` includes the Python file and
/// line, and is logged only on failure.
#[inline(always)]
pub fn require(condition: bool, code: u32, message: &'static str) -> ProgramResult {
    if condition {
        Ok(())
    } else {
        Err(fail(err(code), message))
    }
}

/// Logs `message` and returns `error`.
#[cold]
#[inline(never)]
pub fn fail(error: ProgramError, message: &str) -> ProgramError {
    Line::new().text(message).print();
    error
}

/// Adds the place of a failure to the program log:
/// `vault.balance.py_add(amount).at("vault.py:25")?`.
pub trait At {
    fn at(self, place: &'static str) -> Self;
}

impl<T> At for Result<T, ProgramError> {
    #[inline(always)]
    fn at(self, place: &'static str) -> Self {
        match self {
            Ok(value) => Ok(value),
            Err(error) => Err(report(error, place)),
        }
    }
}

#[cold]
#[inline(never)]
fn report(error: ProgramError, place: &str) -> ProgramError {
    Line::new().text(place).text(": ").text(describe(&error)).print();
    error
}

fn describe(error: &ProgramError) -> &'static str {
    match error {
        ProgramError::ArithmeticOverflow => "arithmetic overflow, or division by zero",
        ProgramError::InsufficientFunds => "not enough lamports",
        ProgramError::Custom(code) => match *code {
            code::INSTRUCTION_DID_NOT_DESERIALIZE => "the instruction data does not match the arguments",
            code::CONSTRAINT_MUT => "the account must be writable",
            code::CONSTRAINT_SIGNER => "the account must sign the transaction",
            code::CONSTRAINT_RENT_EXEMPT => "the account must keep its rent-exempt minimum balance",
            code::CONSTRAINT_SEEDS => "the address does not match the account's seeds",
            code::CONSTRAINT_ADDRESS => "this is not the expected address",
            code::CONSTRAINT_CLOSE => "an account cannot be closed into itself",
            code::CONSTRAINT_DUPLICATE_MUTABLE_ACCOUNT => "the same account was passed twice",
            code::ACCOUNT_DISCRIMINATOR_MISMATCH => "the account has a different type",
            code::ACCOUNT_DID_NOT_DESERIALIZE => "the account data does not have the expected layout",
            code::ACCOUNT_OWNED_BY_WRONG_PROGRAM => "the account does not exist or belongs to another program",
            code::INVALID_PROGRAM_ID => "wrong program address",
            code::ACCOUNT_NOT_SYSTEM_OWNED => "the account already exists or is not a plain wallet",
            code::ACCOUNT_NOT_INITIALIZED => "the account is not initialized",
            code::INVALID_NUMERIC_CONVERSION => "the number does not fit in the target type",
            code::INDEX_OUT_OF_RANGE => "the index is out of range",
            code::VALUE_IS_NONE => "the value is None",
            code::LIST_IS_FULL => "the list is full",
            code::TEXT_IS_FULL => "the text is too long",
            code::NOT_IN_LIST => "the list or text does not contain this value",
            code::INVALID_TEXT => "these bytes are not UTF-8 text",
            code::UNSUPPORTED_LETTER => "`lower()` does not support the letter `Σ`",
            code::EMPTY_SEPARATOR => "the separator is empty",
            code::NOT_A_CHARACTER => "this is not one character",
            code::KEY_IS_MISSING => "the dict or set does not contain this key",
            code::DICT_IS_FULL => "the dict or set is full",
            code::DICT_IS_EMPTY => "the dict or set is empty",
            code::DICT_CHANGED_IN_LOOP => "the dict or set got or lost a key inside a loop over it",
            code::NOT_A_NUMBER => "this text is not a whole number",
            code::NOT_ASCII => "tests like `isdigit()` only support ASCII characters",
            code::LIST_IS_EMPTY => "the list is empty",
            code::OUTSIDE_ACCOUNT_DATA => "outside the account's data, or not a valid value",
            code::NO_RETURNED_VALUE => "the program did not return a value of this type",
            code::OUT_OF_MEMORY => "the accounts of this instruction need too much memory",
            _ => "failed",
        },
        _ => "failed",
    }
}
