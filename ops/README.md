# ops/ — copies of files that live outside the repo

These are **copies for history and review**, not the live files. Editing one
here changes nothing. The live paths are:

| here | live |
|---|---|
| `gigsfill-attack-digest.py` | `/usr/local/bin/gigsfill-attack-digest.py` |
| `fail2ban-filter-gigsfill-webscan.conf` | `/etc/fail2ban/filter.d/gigsfill-webscan.conf` |
| `fail2ban-jail-gigsfill.conf` | `/etc/fail2ban/jail.d/gigsfill.conf` |

After changing a live fail2ban file: `fail2ban-client --test` **before**
`fail2ban-client reload`, then re-copy it here.

`ignoreip` on the webscan jail contains this droplet's public address on
purpose — Playwright and curl checks run from this box against the public
site, and a run that trips a few 404s would otherwise have the server ban
itself.
