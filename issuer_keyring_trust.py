"""Authenticated issuer-key snapshots with durable monotonic anti-rollback."""
from __future__ import annotations
import base64,binascii,hashlib,json,re
from datetime import datetime,timezone
from typing import Any,Callable,Mapping
from trusted_time import TrustedTimeClock
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey,Ed25519PublicKey
ISSUER_KEYRING_SCHEMA="cyber-ia2-issuer-keyring-v1"
_SNAPSHOT_SCHEMA="cyber-ia2-issuer-keyring-snapshot-v1"
_DOMAIN=b"CYBER_IA2_ISSUER_KEYRING_SNAPSHOT_V1\\x00"
_ID=re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$");_SHA=re.compile(r"^[0-9a-f]{64}$")
_MAX_BYTES=262144;_MAX_KEYS=4096;_MAX_AGE=60
class IssuerKeyringTrustError(ValueError): pass
def _canonical(v):
 try: raw=json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
 except (TypeError,ValueError,UnicodeError,RecursionError) as e: raise IssuerKeyringTrustError("Snapshot must be finite JSON.") from e
 if len(raw)>_MAX_BYTES: raise IssuerKeyringTrustError("Snapshot exceeds 256 KiB.")
 return raw
def issuer_keyring_snapshot_bytes(s):
 req={"schema","revision","issued_at","expires_at","keys","revoked_key_ids"}
 if type(s)is not dict or set(s)!=req or type(s["keys"])is not dict or len(s["keys"])>_MAX_KEYS or type(s["revoked_key_ids"])is not list: raise IssuerKeyringTrustError("Snapshot fields are malformed.")
 return _DOMAIN+_canonical(s)
def sign_issuer_keyring_snapshot(s,*,private_key_bytes):
 if not isinstance(private_key_bytes,bytes) or len(private_key_bytes)!=32: raise IssuerKeyringTrustError("Root private key must be 32 bytes.")
 try: sig=Ed25519PrivateKey.from_private_bytes(private_key_bytes).sign(issuer_keyring_snapshot_bytes(s))
 except (TypeError,ValueError) as e: raise IssuerKeyringTrustError("Could not sign snapshot.") from e
 return {"algorithm":"Ed25519","signature":base64.b64encode(sig).decode()}
def _time(v):
 if not isinstance(v,str): raise IssuerKeyringTrustError("Timestamp malformed.")
 try: d=datetime.fromisoformat(v.replace("Z","+00:00"))
 except ValueError as e: raise IssuerKeyringTrustError("Timestamp malformed.") from e
 if d.tzinfo is None or d.utcoffset() is None: raise IssuerKeyringTrustError("Timestamp needs timezone.")
 return d.astimezone(timezone.utc)
class AuthenticatedIssuerKeyringProvider:
 """Root-signed snapshots plus pre-provisioned durable external monotonic checkpoint."""
 def __init__(self,provider,*,trusted_key_id,trusted_public_key,checkpoint_store,clock,max_snapshot_age_seconds=60):
  if not callable(provider) or not isinstance(trusted_key_id,str) or not _ID.fullmatch(trusted_key_id): raise IssuerKeyringTrustError("Provider or root ID invalid.")
  if not isinstance(clock,TrustedTimeClock): raise IssuerKeyringTrustError("A TrustedTimeClock is required; arbitrary or host-local clocks are forbidden.")
  if not isinstance(trusted_public_key,bytes) or len(trusted_public_key)!=32: raise IssuerKeyringTrustError("Root public key must be 32 bytes.")
  if not callable(getattr(checkpoint_store,"read",None)) or not callable(getattr(checkpoint_store,"compare_and_set",None)): raise IssuerKeyringTrustError("External checkpoint required.")
  if isinstance(max_snapshot_age_seconds,bool) or not isinstance(max_snapshot_age_seconds,int) or not 1<=max_snapshot_age_seconds<=60: raise IssuerKeyringTrustError("Snapshot age must be 1..60 seconds.")
  self.p=provider;self.kid=trusted_key_id;self.pub=Ed25519PublicKey.from_public_bytes(trusted_public_key);self.cp=checkpoint_store;self.clock=clock;self.age=max_snapshot_age_seconds
 def __call__(self):
  try:
   e=self.p()
   if not isinstance(e,Mapping) or set(e)!={"snapshot","key_id","algorithm","signature"}: raise IssuerKeyringTrustError("Envelope malformed.")
   kid,alg,enc=e["key_id"],e["algorithm"],e["signature"]
   if kid!=self.kid or alg!="Ed25519": raise IssuerKeyringTrustError("Root identity or algorithm untrusted.")
   signed=issuer_keyring_snapshot_bytes(e["snapshot"]);s=json.loads(signed[len(_DOMAIN):].decode())
   if not isinstance(enc,str) or len(enc)>128: raise IssuerKeyringTrustError("Signature encoding malformed.")
   try:
    sig=base64.b64decode(enc,validate=True)
    if len(sig)!=64: raise ValueError()
    self.pub.verify(sig,signed)
   except (ValueError,TypeError,binascii.Error,InvalidSignature) as x: raise IssuerKeyringTrustError("Signature invalid.") from x
   rev=s["revision"]
   if s["schema"]!=_SNAPSHOT_SCHEMA or isinstance(rev,bool) or not isinstance(rev,int) or rev<1: raise IssuerKeyringTrustError("Schema or revision invalid.")
   issued,expires=_time(s["issued_at"]),_time(s["expires_at"]);now=self.clock()
   if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None: raise IssuerKeyringTrustError("Clock must be timezone-aware.")
   now=now.astimezone(timezone.utc)
   if expires<=issued or (expires-issued).total_seconds()>self.age or issued>now or expires<=now: raise IssuerKeyringTrustError("Snapshot stale or outside freshness window.")
   keys={}
   for k,v in s["keys"].items():
    if not isinstance(k,str) or not _ID.fullmatch(k) or not isinstance(v,str) or len(v)>64: raise IssuerKeyringTrustError("Issuer key entry malformed.")
    try: raw=base64.b64decode(v,validate=True)
    except (ValueError,binascii.Error) as x: raise IssuerKeyringTrustError("Public key encoding invalid.") from x
    if len(raw)!=32: raise IssuerKeyringTrustError("Issuer key must be 32 bytes.")
    keys[k]=raw
   revoked=s["revoked_key_ids"]
   if len(revoked)>_MAX_KEYS or any(not isinstance(x,str) or not _ID.fullmatch(x) for x in revoked) or len(revoked)!=len(set(revoked)): raise IssuerKeyringTrustError("Revocation list malformed.")
   if set(keys)&set(revoked): raise IssuerKeyringTrustError("Revoked key remains trusted.")
   fp=hashlib.sha256(signed).hexdigest();cp=self.cp.read()
   if cp is None: raise IssuerKeyringTrustError("Checkpoint uninitialized; provision out of band.")
   if not isinstance(cp,Mapping) or set(cp)!={"revision","fingerprint"}: raise IssuerKeyringTrustError("Checkpoint malformed.")
   old,oldfp=cp["revision"],cp["fingerprint"]
   if isinstance(old,bool) or not isinstance(old,int) or old<1 or not isinstance(oldfp,str) or not _SHA.fullmatch(oldfp): raise IssuerKeyringTrustError("Checkpoint values invalid.")
   if rev<old: raise IssuerKeyringTrustError("Revision rollback detected.")
   if rev==old:
    if fp!=oldfp: raise IssuerKeyringTrustError("Content changed without revision increment.")
   else:
    if self.cp.compare_and_set(old,rev,fp)is not True: raise IssuerKeyringTrustError("Checkpoint CAS failed or ambiguous.")
    done=self.cp.read()
    if not isinstance(done,Mapping) or set(done)!={"revision","fingerprint"} or type(done.get("revision"))is not int or done.get("revision")!=rev or done.get("fingerprint")!=fp: raise IssuerKeyringTrustError("Checkpoint read-after-write mismatch.")
   end=self.clock()
   if not isinstance(end,datetime) or end.tzinfo is None or end.utcoffset() is None or expires<=end.astimezone(timezone.utc): raise IssuerKeyringTrustError("Snapshot expired during checkpoint I/O.")
   return {"schema":ISSUER_KEYRING_SCHEMA,"revision":rev,"trusted_public_keys":keys,"revoked_key_ids":frozenset(revoked)}
  except IssuerKeyringTrustError: raise
  except Exception as x: raise IssuerKeyringTrustError("Issuer trust provider failed closed.") from x
__all__=["ISSUER_KEYRING_SCHEMA","IssuerKeyringTrustError","AuthenticatedIssuerKeyringProvider","issuer_keyring_snapshot_bytes","sign_issuer_keyring_snapshot"]
