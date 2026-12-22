//! `invoke`: calls to any program.

use crate::errors::{code, err};
use pinocchio::{
    cpi::{invoke_signed, invoke_signed_with_bounds, Signer},
    instruction::{InstructionAccount, InstructionView},
    AccountView, ProgramResult,
};

/// An account passed to another program, with the rights it gets there.
pub struct Pass<'a> {
    pub account: &'a AccountView,
    pub writable: bool,
    pub signer: bool,
}

impl<'a> Pass<'a> {
    #[inline(always)]
    pub fn new(account: &'a AccountView, writable: bool, signer: bool) -> Self {
        Pass { account, writable, signer }
    }

    #[inline(always)]
    fn meta(&self) -> InstructionAccount<'a> {
        InstructionAccount::new(self.account.address(), self.writable, self.signer)
    }
}

#[inline(always)]
pub fn invoke<const N: usize>(
    program: &AccountView,
    accounts: [Pass; N],
    data: &[u8],
    signers: &[Signer],
) -> ProgramResult {
    let metas: [InstructionAccount; N] = core::array::from_fn(|i| accounts[i].meta());
    let views: [&AccountView; N] = core::array::from_fn(|i| accounts[i].account);
    let instruction = InstructionView { program_id: program.address(), accounts: &metas, data };
    invoke_signed(&instruction, &views, signers)
}

/// The most accounts a call with `*rest` can pass (they are kept on the stack).
const MAX_ACCOUNTS: usize = 32;

/// Like `invoke`, followed by all of `rest` with the rights the transaction
/// gives them. `authority` also signs where it is in `rest`.
#[inline(never)]
pub fn invoke_with_rest(
    program: &AccountView,
    accounts: &[Pass],
    rest: &[AccountView],
    authority: Option<&AccountView>,
    data: &[u8],
    signers: &[Signer],
) -> ProgramResult {
    let count = accounts.len() + rest.len();
    if count > MAX_ACCOUNTS {
        return Err(err(code::LIST_IS_FULL));
    }
    let mut metas: [InstructionAccount; MAX_ACCOUNTS] =
        core::array::from_fn(|_| InstructionAccount::readonly(program.address()));
    let mut views: [&AccountView; MAX_ACCOUNTS] = [program; MAX_ACCOUNTS];
    for (i, pass) in accounts.iter().enumerate() {
        metas[i] = pass.meta();
        views[i] = pass.account;
    }
    for (i, view) in rest.iter().enumerate() {
        let signer = view.is_signer() || authority.is_some_and(|a| a.address() == view.address());
        metas[accounts.len() + i] = InstructionAccount::new(view.address(), view.is_writable(), signer);
        views[accounts.len() + i] = view;
    }
    let instruction = InstructionView { program_id: program.address(), accounts: &metas[..count], data };
    invoke_signed_with_bounds::<MAX_ACCOUNTS, _>(&instruction, &views[..count], signers)
}
