"""The borrower turns the own wallet address into a program, with the real loader of a real validator."""
import json, subprocess, sys, time
from pathlib import Path
from suncoil.client import Address, Cluster, Keypair, TransactionFailed, RpcError, sol, token_address
C=Path("WORK"); HERE=Path(__file__).parent
KNOWN={"token_program":"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA","associated_token_program":"ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL","system_program":"11111111111111111111111111111111"}
ids={"a":json.loads((C/"out/p2p_loan_a/idl.json").read_text())["address"],"b":str(Keypair().address)}
v=subprocess.Popen(["solana-test-validator","--ledger",str(HERE/"ledger"),"--reset","--quiet","--rpc-port","18899","--faucet-port","19911","--gossip-port","18011",
  "--bpf-program",ids["a"],str(C/"out/p2p_loan_a/program.so"),"--bpf-program",ids["b"],str(C/"out/p2p_loan_b/program.so")],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
    chain=Cluster("http://127.0.0.1:18899")
    for _ in range(120):
        try:
            if chain.request("getHealth")=="ok" and chain.slot>2: break
        except RpcError: pass
        time.sleep(.5)
    chain.payer=bank=chain.wallet(sol(100))
    for version in "ab":
        for evil in (False,True):
            p=chain.load(json.loads((C/f"out/p2p_loan_{version}/idl.json").read_text()),address=Address(ids[version]))
            borrower,lender=chain.wallet(sol(20)),chain.wallet(sol(5))
            gold,cash=chain.create_mint(authority=bank,decimals=0),chain.create_mint(authority=bank,decimals=0)
            bg=chain.mint_tokens(mint=gold,owner=borrower,authority=bank,amount=1000); lc=chain.mint_tokens(mint=cash,owner=lender,authority=bank,amount=500)
            bc=chain.create_token_account(payer=bank,owner=borrower,mint=cash); lg=chain.create_token_account(payer=bank,owner=lender,mint=gold)
            loan=Address.derive(p.address,b"loan",bytes(borrower.address),(1).to_bytes(8,"little")); vault=token_address(owner=loan,mint=gold)
            def call(name,**k):
                names={a["name"] for a in p.instructions[name]._idl["accounts"] if "address" not in a}
                return p.instructions[name](**k,**{n:Address(x) for n,x in KNOWN.items() if n in names},fee_payer=bank)
            call("request",borrower=borrower,collateral_mint=gold,loan_mint=cash,loan=loan,borrower_collateral=bg,vault=vault,id=1,collateral=1000,principal=500,repayment=600,duration=1)
            call("fund",lender=lender,loan=loan,lender_tokens=lc,borrower_tokens=bc)
            if evil:
                [q.unlink(missing_ok=True) for q in (HERE/"borrower.json",HERE/"bank.json")]

                from suncoil.client.instructions import transfer
                chain.send(transfer(source=borrower,target=bank,lamports=chain.balance(borrower)),fee_payer=bank)
                borrower.save(HERE/"borrower.json"); bank.save(HERE/"bank.json")
                r=subprocess.run(["solana","program","deploy","--url","http://127.0.0.1:18899","--keypair",str(HERE/"bank.json"),"--program-id",str(HERE/"borrower.json"),"--use-rpc",str(C/"out/split_jar_b/program.so")],capture_output=True,text=True)
                info=chain.account(borrower); print("  borrower is now a program:",info and info.executable,r.stderr[-200:])
            time.sleep(4)
            try:
                call("claim",lender=lender,borrower=borrower.address,loan=loan,lender_collateral=lg,vault=vault); result="claimed"
            except TransactionFailed as e: result="REFUSED: "+e.message
            print(version,"attack" if evil else "normal",result,"| lender got",chain.token_balance(mint=gold,owner=lender),flush=True)
finally:
    v.terminate(); v.wait(timeout=20)
