//! One module per instruction.

pub mod create_treasury;
pub mod remove_spender;
pub mod set_spender;
pub mod spend;
pub mod withdraw;

pub use create_treasury::*;
pub use remove_spender::*;
pub use set_spender::*;
pub use spend::*;
pub use withdraw::*;
