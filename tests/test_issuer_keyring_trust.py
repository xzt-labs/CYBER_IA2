import base64,copy,hashlib,unittest
from datetime import datetime,timezone
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from issuer_keyring_trust import *
from trusted_time_test_utils import trusted_clock
NOW=datetime(2026,12,18,15,0,tzinfo=timezone.utc)
class CP:
 def __init__(self,r,f):self.v={"revision":r,"fingerprint":f};self.mode="";self.reads=0
 def read(self):
  x=dict(self.v)
  if self.mode=="bad":
   self.reads+=1
   if self.reads>=2:x["revision"]=float(x["revision"])
  return x
 def compare_and_set(self,o,n,f):
  if self.mode=="false" or self.v["revision"]!=o:return False
  self.v={"revision":n,"fingerprint":f}
  if self.mode=="timeout":raise TimeoutError()
  return True
class Missing:
 def read(self):return None
 def compare_and_set(self,*a):return False
class Tests(unittest.TestCase):
 def test_domain_separator_ends_in_a_nul_byte(self):
  self.assertTrue(issuer_keyring_snapshot_bytes(self.s).startswith(b"CYBER_IA2_ISSUER_KEYRING_SNAPSHOT_V1\x00"))

 def setUp(self):
  self.root=Ed25519PrivateKey.generate();self.priv=self.root.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption());self.pub=self.root.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
  self.issuer=Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
  self.s={"schema":"cyber-ia2-issuer-keyring-snapshot-v1","revision":1,"issued_at":"2026-12-18T14:59:30Z","expires_at":"2026-12-18T15:00:30Z","keys":{"issuer-01":base64.b64encode(self.issuer).decode()},"revoked_key_ids":[]}
  self.cp=CP(1,hashlib.sha256(issuer_keyring_snapshot_bytes(self.s)).hexdigest());self.e=self.env()
 def env(self):return {"snapshot":copy.deepcopy(self.s),"key_id":"root-01",**sign_issuer_keyring_snapshot(self.s,private_key_bytes=self.priv)}
 def p(self,cp=None):return AuthenticatedIssuerKeyringProvider(lambda:copy.deepcopy(self.e),trusted_key_id="root-01",trusted_public_key=self.pub,checkpoint_store=cp or self.cp,clock=trusted_clock(lambda:NOW))
 def change(self,**kw):self.s=dict(self.s,**kw);self.e=self.env()
 def test_accepts_live_verifier_schema(self):
  x=self.p()();self.assertEqual(x["schema"],"cyber-ia2-issuer-keyring-v1");self.assertEqual(x["trusted_public_keys"]["issuer-01"],self.issuer)
 def test_missing_checkpoint(self):
  with self.assertRaisesRegex(IssuerKeyringTrustError,"uninitialized"):self.p(Missing())()
 def test_rollback_and_same_revision_mutation(self):
  self.change(revision=2);self.p()();self.change(revision=1)
  with self.assertRaisesRegex(IssuerKeyringTrustError,"rollback"):self.p()()
  self.change(revision=2,keys={})
  with self.assertRaisesRegex(IssuerKeyringTrustError,"without revision"):self.p()()
 def test_revocation_new_revision(self):
  self.change(revision=2,keys={},revoked_key_ids=["issuer-01"]);x=self.p()()
  self.assertNotIn("issuer-01",x["trusted_public_keys"]);self.assertIn("issuer-01",x["revoked_key_ids"])
 def test_invalid_signature_and_root(self):
  self.e["signature"]="A"*88
  with self.assertRaisesRegex(IssuerKeyringTrustError,"Signature invalid"):self.p()()
  self.e=self.env();self.e["key_id"]="other"
  with self.assertRaisesRegex(IssuerKeyringTrustError,"identity"):self.p()()
 def test_ambiguous_cas_reconciles_retry(self):
  self.change(revision=2);self.cp.mode="timeout"
  with self.assertRaisesRegex(IssuerKeyringTrustError,"failed closed"):self.p()()
  self.cp.mode="";self.assertEqual(self.p()()["revision"],2)
 def test_cas_false_and_bad_readback(self):
  self.change(revision=2);self.cp.mode="false"
  with self.assertRaisesRegex(IssuerKeyringTrustError,"CAS failed"):self.p()()
  self.cp.mode="bad";self.cp.reads=0
  with self.assertRaisesRegex(IssuerKeyringTrustError,"read-after-write"):self.p()()
 def test_malformed_revocation(self):
  self.change(revision=2,revoked_key_ids=["bad id"])
  with self.assertRaisesRegex(IssuerKeyringTrustError,"Revocation list"):self.p()()
if __name__=="__main__":unittest.main()
