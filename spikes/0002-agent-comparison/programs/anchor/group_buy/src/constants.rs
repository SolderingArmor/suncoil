//! Seeds of the program derived addresses.

use anchor_lang::prelude::*;

/// First seed of a `Sale`, followed by the seller and the id.
#[constant]
pub const SALE_SEED: &[u8] = b"sale";

/// First seed of an `Order`, followed by the sale and the buyer.
#[constant]
pub const ORDER_SEED: &[u8] = b"order";
