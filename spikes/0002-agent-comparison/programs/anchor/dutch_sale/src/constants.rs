//! Constants of the program.
use anchor_lang::prelude::*;

/// First seed of every `Sale` address.
#[constant]
pub const SALE_SEED: &[u8] = b"sale";

/// Prices are lamports for this many base units of the token.
#[constant]
pub const PRICE_UNIT: u64 = 1_000_000;
