#!/bin/sh
# One-time migration: the estate workstream's memos become the first three
# live matters (program/01 M3.3). Run through the cases CLI (dogfood).
# Idempotent: open_matter is idempotent by slug; re-runs re-log evidence
# (the ledger keeps history — run once).
set -e
D="data/cases.sqlite"
K="python -m kainos.cli"

# ── matter 1: benefits (memo 05) ──
$K cases open --db $D --title "Benefits gate: SSI and the 24k holding" \
  --jurisdiction ga --owner senneseph \
  --question "With an SSI needs-based claim and a ~\$24,000 cash holding (~\$13,000 earmarked for credit-card debt), what is the runway, and which holding decisions must SSI resource rules make first?" \
  --as-of 2026-11-27 > /dev/null
$K cases evidence --db $D --matter "matter:benefits-gate-ssi-and-the-24k-holding" \
  --kind web-source --source "estate/plan/05-benefits-and-ventures.md (mod-kl)" \
  --quote "SSI is needs-based, and \$24k of cash is a resource denial" \
  --note "memo: SSI resource limit \$2,000 (2026); ~12-month runway; ~\$13k to credit-card debt" \
  --as-of 2026-11-27 > /dev/null
$K cases deadline --db $D --matter "matter:benefits-gate-ssi-and-the-24k-holding" \
  --label ssi-runway-exhausted --due 2027-11-27 \
  --basis "memo 05: ~12-month runway at the \$2,000/mo burn (approximate — the SSA consult replaces it)" \
  --as-of 2026-11-27 > /dev/null
$K cases question --db $D --matter "matter:benefits-gate-ssi-and-the-24k-holding" \
  --question "Work credits enough for SSDI, or SSI-only? (Uber self-employment accrues credits — how long has he been driving?)" \
  --owner senneseph --due 2026-12-15 --as-of 2026-11-27 > /dev/null
$K cases question --db $D --matter "matter:benefits-gate-ssi-and-the-24k-holding" \
  --question "Who is the partner, and what are they bringing (cash, labor, a building)?" \
  --owner senneseph --as-of 2026-11-27 > /dev/null

# ── matter 2: entities (memo 06, the master frame) ──
$K cases open --db $D --title "Vow-of-poverty entities: organizations own the ventures" \
  --jurisdiction ga --owner senneseph \
  --question "How are the organizations (religious / charitable / LLCs) structured so the ventures are owned by the organizations FIRST and the owner holds no personal equity, per the vow of poverty?" \
  --as-of 2026-11-27 > /dev/null
$K cases evidence --db $D --matter "matter:vow-of-poverty-entities-organizations-own-the-ventures" \
  --kind web-source --source "estate/plan/06-vow-of-poverty-frame.md (mod-kl)" \
  --quote "the organizations execute his ideas first" \
  --note "master frame 2026-11-26: ULC ordained minister; ventures possibly not-for-profit / tax-exempt" \
  --as-of 2026-11-27 > /dev/null
$K cases question --db $D --matter "matter:vow-of-poverty-entities-organizations-own-the-ventures" \
  --question "Is the Discordia/Kibology community a real, meeting, practicing congregation (religious org viable) or an identity he carries individually (charitable org only)?" \
  --owner senneseph --due 2026-12-15 --as-of 2026-11-27 > /dev/null

# ── matter 3: ideas / IP (memo 05 ideas + memo 06) ──
$K cases open --db $D --title "Ideas and IP: group home, public house, public kitchen" \
  --jurisdiction ga --owner senneseph \
  --question "Of the three ideas (group home for MH residents, neighborhood public house, public kitchen), which executes first through the organizations, and who owns the IP / licenses / permits?" \
  --as-of 2026-11-27 > /dev/null
$K cases evidence --db $D --matter "matter:ideas-and-ip-group-home-public-house-public-kitchen" \
  --kind web-source --source "estate/plan/05-benefits-and-ventures.md (mod-kl)" \
  --quote "apartment-dense neighborhood = demand thesis" \
  --note "three ideas; execution blocked on the benefits gate + a building; a kitchen license needs an inspected space" \
  --as-of 2026-11-27 > /dev/null
$K cases question --db $D --matter "matter:ideas-and-ip-group-home-public-house-public-kitchen" \
  --question "Which neighborhood/county (zoning + DPH), and is a building identified for the public house + kitchen (annex / rental / partner's)?" \
  --owner senneseph --due 2026-12-31 --as-of 2026-11-27 > /dev/null

echo "=== MIGRATION DONE ==="
$K cases matters --db $D
