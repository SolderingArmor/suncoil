//! Constants that clients need too.

use anchor_lang::prelude::*;

/// First seed of the address of every gift card.
#[constant]
pub const CARD_SEED: &[u8] = b"card";
