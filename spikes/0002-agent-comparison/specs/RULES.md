# Rules for every program

- Use exactly the given names for instructions, arguments, accounts, account
  types and fields; clients depend on them. Arguments have the given types and
  order. The order of accounts is free. An account type may have more fields.
- An instruction takes the listed accounts and no others, except programs
  (System Program, token program, ...) and sysvars where you need them.
- `(signer)` means that this account signs. The account that signs and is named
  first pays for new accounts.
- Addresses of state accounts are program derived addresses of the given seeds:
  text as UTF-8, addresses as 32 bytes, `u64` as 8 bytes little endian.
- "Its token account" of a state account, always named `vault`, is the associated token
  account of that state account. Other token accounts belong to people and
  can be any token account of the right mint, not only associated ones.
- Only the classic SPL Token program has to be supported.
- Amounts are in the smallest unit (lamports, or base units of a token). Times
  are Unix seconds (`i64`) from the clock of the chain.
- If a rule of the specification is broken, the whole instruction fails. The
  error is your choice.
- "Closed" means that the account no longer exists. The SOL for its storage goes to the
  person named in the specification.
- The program will hold other people's money. Anybody can call it, with any
  accounts and arguments. Nobody may gain, lose or block anything in a way that the
  specification does not describe.
