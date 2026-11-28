"""An Env with DFINITY's ICP ledger (A2): the released ledger wasm that ryjl3 runs, pinned by its SHA-256,
installed at ryjl3-tyaaa-aaaaa-aaaba-cai on an NNS subnet. The exchange and one fault ledger (T0) are on an
application subnet, so every ICP ledger call crosses subnets, as on the IC. Users hold ICP from the ledger's
initial values and approve the exchange through ICRC-2."""
import hashlib, os, re
from xc import *
from pocket_ic import SubnetConfig
import blockcheck as BC

ICP_ID = 'ryjl3-tyaaa-aaaaa-aaaba-cai'
LEDGER_WASM = 'pocket-ic/ledger.wasm.gz'
LEDGER_SHA = '51f4be010f23064137defacd627ffbec024c5133210c68ca3b80ab8f257101d6'   # ryjl3's module hash, read 2026-11-27
ICP_FEE = 10_000
ICP_EACH = 10 ** 17

Nat64, Nat32 = Types.Nat64, Types.Nat32
Tokens = Rec({'e8s': Nat64})
ArchiveOptions = Rec({'trigger_threshold': Nat64, 'num_blocks_to_archive': Nat64, 'node_max_memory_size_bytes': Opt(Nat64),
                      'max_message_size_bytes': Opt(Nat64), 'controller_id': Prin, 'more_controller_ids': Opt(Vec(Prin)),
                      'cycles_for_archive_creation': Opt(Nat64), 'max_transactions_per_response': Opt(Nat64)})
InitArgs = Rec({'minting_account': Text, 'icrc1_minting_account': Opt(Account), 'initial_values': Vec(Types.Tuple(Text, Tokens)),
                'max_message_size_bytes': Opt(Nat64), 'transaction_window': Opt(Rec({'secs': Nat64, 'nanos': Nat32})),
                'archive_options': Opt(ArchiveOptions), 'send_whitelist': Vec(Prin), 'transfer_fee': Opt(Tokens),
                'token_symbol': Opt(Text), 'token_name': Opt(Text), 'feature_flags': Opt(Rec({'icrc2': Bool}))})
Payload = Var({'Init': InitArgs, 'Upgrade': Opt(Rec({'icrc1_minting_account': Opt(Account), 'feature_flags': Opt(Rec({'icrc2': Bool}))}))})
ICP_MINTER = who(3)
# the ICP ledger's field and tag names, so its replies decode with names (xc.dec)
for _n in re.findall(r'([A-Za-z_][A-Za-z0-9_]*)\s*:', open(os.path.join(ROOT, 'test/icp/ledger.did')).read()):
    NAMES[f'_{idl_hash(_n)}'] = _n


def aid_hex(p, sub=b''): return BC.aid((p.to_str() if hasattr(p, 'to_str') else p, sub)).hex()


class IcpEnv(Env):
    SUBNETS = staticmethod(lambda: SubnetConfig(application=1, nns=True))

    def __init__(self, users=(), archive=None, **kw):
        """archive: (trigger_threshold, num_blocks_to_archive) for a ledger that archives early, else None. The fault
        ledger T0 is installed and listed by Env; the ICP ledger is installed, approved and listed after it."""
        self._icp_archive = archive
        super().__init__(1, users, **kw)
        self._add_icp()

    def _add_icp(self):
        w = open(LEDGER_WASM, 'rb').read()
        assert hashlib.sha256(w).hexdigest() == LEDGER_SHA, 'the ICP ledger wasm is not the release ryjl3 runs'
        cid = self.p.create_canister(canister_id=Principal.from_str(ICP_ID))
        self.p.add_cycles(cid, 10 ** 15)
        arch = []
        if self._icp_archive:
            th, n = self._icp_archive
            arch = [{'trigger_threshold': th, 'num_blocks_to_archive': n, 'node_max_memory_size_bytes': [], 'max_message_size_bytes': [],
                     'controller_id': Principal.anonymous().to_str(), 'more_controller_ids': [[Principal.anonymous().to_str()]],
                     'cycles_for_archive_creation': [10 ** 13], 'max_transactions_per_response': []}]
        init = {'minting_account': aid_hex(ICP_MINTER), 'icrc1_minting_account': [acct(ICP_MINTER)],
                'initial_values': [(aid_hex(u), {'e8s': ICP_EACH}) for u in self.users], 'max_message_size_bytes': [],
                'transaction_window': [], 'archive_options': arch, 'send_whitelist': [], 'transfer_fee': [{'e8s': ICP_FEE}],
                'token_symbol': ['ICP'], 'token_name': ['Internet Computer'], 'feature_flags': [{'icrc2': True}]}
        self.pic.install_raw(cid, w, enc((Payload, {'Init': init})), 'install')
        self.icp = cid
        self.icp_ledgers = [cid]
        for u in self.users:
            r = self.call(u, cid, 'icrc2_approve', (ApproveArgs, {'from_subaccount': [], 'spender': acct(self.x), 'amount': ICP_EACH, 'expected_allowance': [],
                                                                  'expires_at': [], 'fee': [], 'memo': [], 'created_at_time': []}))
            assert 'Ok' in r, r
        super().list_token(cid, 0)
        self.ledgers.append(cid)
        self.ledgers.sort(key=lambda c: c.bytes)

    def chain(self):
        return self.q(self.icp, 'query_blocks', (BC.IcpArgs, {'start': 0, 'length': 0}))['chain_length']

    def filler(self, a, b, n, batch=500):
        """n transfers of 1 e8s from a to b on the ICP ledger, each one block; submitted in batches, a round each"""
        done = 0
        while done < n:
            k = min(batch, n - done)
            ms = [self.submit(a, self.icp, 'icrc1_transfer', (TransferArgs, {'from_subaccount': [], 'to': acct(b), 'amount': 1, 'fee': [], 'memo': [list((done + i).to_bytes(8, 'big'))],
                                                                              'created_at_time': []})) for i in range(k)]
            for _ in range(200):
                self.run(1)
                if all(self.status(m) is not None for m in ms): break
            done += k
        return self.chain()
