# Security

**Reporting.** Tell the repository owner privately. Do not open an issue with real names, amounts
or credentials in it.

**In place**

- Role and site checks on the server for every read and write
- PINs hashed with scrypt, lockout after five wrong attempts, sessions that expire and can be ended
- Session tokens stored only as hashes on the server
- Append-only history, enforced by database triggers
- Content security policy, and no user text rendered as HTML
- A single switch, `WRITES_ENABLED=false`, that stops all writes

**Not in place yet**

- Rate limiting by network address. Add it at the reverse proxy
- Forced PIN change, and self-service PIN reset
- An independent security review

**Never commit** staff, farmer or customer data, spreadsheet exports, or credentials. `.gitignore`
blocks PDF, Excel, CSV and database files as a safety net.
