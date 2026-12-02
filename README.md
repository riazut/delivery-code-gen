# DeliveryCourt — On-Chain Delivery Judge for Freelance & Gig Deals

An [Intelligent Contract](https://docs.genlayer.com) for GenLayer that settles the oldest argument in online work — **"was the work delivered as agreed?"** — with a neutral, on-chain verdict produced by validator consensus, instead of a platform's support desk or one side's word.

**File:** `delivery_court.py` · **Category:** Intelligent Contracts · **Network:** GenLayer Studio / Testnet Clarke

---

## The trust problem

A buyer hires a freelancer: *"Build my landing page — it must show the company logo, a pricing table with 3 plans, and a working contact form."* The freelancer sends a link and says "done." The buyer says the pricing table is missing. Who decides?

- A normal smart contract can't: the agreement is natural language and the evidence is a live web page — neither is deterministic data.
- A platform can, but it's a trusted intermediary both sides must accept.
- A single AI call can't be trusted either: one model, one operator, no verifiability.

DeliveryCourt is built for exactly the gap GenLayer exists to fill: a decision that **requires judgment over real-world evidence**, made by a **decentralized validator set** under an equivalence rule the contract defines, and **recorded on-chain** where both parties (and anyone else) can verify it forever.

## What it does

| Step | Who | Action |
|------|-----|--------|
| 1 | **Buyer** | `create_deal(seller, title, requirements)` — registers the deal with a checklist of concrete delivery requirements, one per line. |
| 2 | **Seller** | `submit_delivery(deal_id, url)` — submits a public URL showing the finished work. Can be replaced any time before judgment. |
| 3 | **Anyone** | `judge_delivery(deal_id)` — triggers the consensus judgment. The caller decides nothing; the validators do. |
| 4 | — | Verdict is stored on-chain: `RELEASE` (every requirement met) or `REJECT`, plus the per-requirement checklist and a short judges' summary. |

The buyer can also `cancel_deal` while no delivery has been submitted.

## How it works, step by step

1. **Deal registration (deterministic).** The caller's address is recorded as the buyer (`gl.message.sender_address`). Requirements are validated and capped (1–8 items, ≤200 chars each) because every requirement ends up in a judging prompt that every validator must run — unbounded input would make consensus rounds slow and costly.
2. **Delivery (deterministic).** Only the registered seller can submit, and only a public `http(s)` URL is accepted — every validator must be able to fetch the same page independently.
3. **Judgment (non-deterministic, consensus-checked).** Inside `judge_delivery`:
   - The leader validator fetches the delivery page as text (`gl.nondet.web.render`) and asks an LLM (`gl.nondet.exec_prompt`, JSON format) to score **each requirement** met/not met, judging *only* from the page: anything not clearly shown counts as not met.
   - Every other validator **independently re-fetches the page and re-runs the same judgment**, then compares **only the decision field** — the boolean checklist. This is the *partial field matching* pattern from the GenLayer docs: the free-text summary is analysis, not decision, and two honest judges will always word it differently, so it is never compared.
   - The comparison runs through a custom validator with `gl.vm.run_nondet_unsafe`, the pattern the docs recommend for production contracts.
4. **Verdict (deterministic again).** Only after consensus does the contract derive the outcome from the *agreed* checklist — `RELEASE` if and only if every requirement is met — and write it to storage together with the checklist (`"1,0,1"`-style) and the leader's summary.

### Error handling is classified, not blind

- **Delivery page unreachable** (fetch fails or the page is effectively empty): the leader raises `DELIVERY_UNREACHABLE`. A validator agrees *only if it hits the same failure* — a dead page is a fact about the world, not one node's opinion. The agreed error aborts the transaction, **no state changes**, and the deal stays `DELIVERED` so it can be judged again when the page is back.
- **Malformed LLM answer** (`JUDGMENT_UNPARSEABLE`): validators *disagree*, forcing a leader rotation and a fresh attempt, instead of locking one node's broken output into state.

## Method reference

| Method | Type | Description |
|--------|------|-------------|
| `create_deal(seller, title, requirements)` | write | Register a deal as the buyer. `requirements` = one requirement per line. Returns the deal id (sequential, from 1). |
| `submit_delivery(deal_id, delivery_url)` | write | Seller only. Submit/replace the delivery page URL while the deal is `OPEN` or `DELIVERED`. |
| `judge_delivery(deal_id)` | write | Anyone. Runs the consensus judgment; returns and records `RELEASE` or `REJECT`. |
| `cancel_deal(deal_id)` | write | Buyer only, only while `OPEN`. |
| `get_deal(deal_id)` | view | Full public record: parties, title, requirements, URL, status, checklist, met/total counts, summary. |
| `get_deal_count()` | view | Number of deals created; ids run `1..count`, so frontends can enumerate all deals via `get_deal`. |

Deal statuses: `OPEN` → `DELIVERED` → `RELEASE` / `REJECT`, or `OPEN` → `CANCELLED`.

## Deploy & test in GenLayer Studio

1. Open **GenLayer Studio** (studio.genlayer.com) and create a new contract file.
2. Paste the full contents of `delivery_court.py` and deploy it (no constructor arguments). If Studio inserts its own runner header for its environment, keep Studio's header line — the `# { "Depends": ... }` line pins the GenVM runner build.
3. (Optional, local) Lint before deploying with the GenVM linter: `genvm-lint check delivery_court.py`.
4. Run the example flow below from the contract's interaction panel. Studio lets you switch the active account — use one account as the **buyer** and a second account as the **seller**.

## Example interactions & expected outcomes

**Scenario A — full delivery → `RELEASE`**

1. As **buyer**: `create_deal(seller = <seller address>, title = "Landing page for Riaz Studio", requirements = "Page shows the company name 'Riaz Studio' in a header\nPage has a pricing table with exactly 3 plans\nPage has a contact form with name, email and message fields")` → returns deal id `1`, status `OPEN`.
2. As **seller**: `submit_delivery(1, "https://your-delivery-page.example/")` → status `DELIVERED`.
3. As anyone: `judge_delivery(1)` → returns `"RELEASE"`.
4. `get_deal(1)` → `status: "RELEASE"`, `checks: "1,1,1"`, `met_count: 3`, `total_count: 3`, and a summary such as *"The page shows the Riaz Studio header, a 3-plan pricing table, and a contact form with all required fields."*

**Scenario B — partial delivery → `REJECT`**

Same deal, but the delivered page has no pricing table. `judge_delivery` returns `"REJECT"`; `get_deal` shows `checks: "1,0,1"`, `met_count: 2` — the buyer can see *exactly which* requirement failed. (A judged deal is final — a fixed delivery is registered as a new deal; see Limitations.)

**Scenario C — dead delivery link**

The seller submits a URL that returns nothing. `judge_delivery` fails with the user error `DELIVERY_UNREACHABLE`; the deal remains `DELIVERED` and can be re-judged once the page is reachable (or the seller submits a corrected URL first).

## Design decisions

- **Verdicts only — no escrow.** The contract records the decision; it does not hold or move GEN. Paying native GEN out to an external wallet goes through the EVM ghost-contract interface, which is a separate concern from judging. DeliveryCourt is the *adjudication primitive*: an escrow contract, marketplace, or frontend reads the verdict and acts on it. This keeps the contract small, auditable, and focused on the one thing that needs consensus.
- **Checklist, not vibes.** The LLM never returns a free-form verdict. It returns one boolean per requirement, and *that list* is the consensus decision field — structured, comparable, and explainable on-chain.
- **Requirements are stored as one newline-joined string**, and the checklist as one `"1,0,1"` string. Only scalar fields live in storage, keeping the layout simple and fully specified; any frontend can decode both with a split.
- **State updates store a complete fresh `Deal` record** (see `_updated`) rather than mutating a stored record field-by-field, so every transition is a single explicit write of consensus-agreed values.
- **Framing.** Per the GenLayer docs' own guidance, this is an *agreed deliverable-adjudication / arbitration primitive* between two consenting parties — not a legal court, and verdicts are not legal judgments.

## Limitations

- **Public evidence only.** Validators must be able to fetch the delivery page without login. Work behind authentication, or files sent privately, cannot be judged.
- **The verdict is a snapshot.** It reflects the page as fetched at judgment time. If the page changes afterwards, the recorded verdict does not.
- **A judged deal is final.** After `RELEASE`/`REJECT` there is no re-judgment or appeal inside this contract (the protocol-level appeal window for the judgment transaction itself still applies). A corrected delivery needs a new deal.
- **Judgment quality depends on requirement quality.** Concrete, page-checkable requirements ("pricing table with 3 plans") judge reliably; subjective ones ("beautiful design") will divide validators and may leave transactions undetermined.
- **Text only.** The page is judged as rendered text; purely visual requirements (layout, colors in images) are out of scope for this version.
- **No funds, no deadlines, no partial payments** in this version — see Design decisions. Natural next steps: an escrow companion contract that releases on `RELEASE`, delivery deadlines, and screenshot-based judging for visual requirements.

## Sources

Built against the current official documentation (checked Dec 2, 2026):

- Equivalence Principle — leader/validator patterns, partial field matching, `run_nondet_unsafe`: https://docs.genlayer.com/developers/intelligent-contracts/equivalence-principle
- Your First Intelligent Contract / non-deterministic blocks: https://docs.genlayer.com/developers/intelligent-contracts/first-intelligent-contract
- Storage (TreeMap, `@allow_storage` dataclasses, sized integers): https://docs.genlayer.com/developers/intelligent-contracts/storage
- Error handling (`gl.vm.UserError`, error classification for consensus): full documentation, "Error Handling" — https://docs.genlayer.com
- When to Use GenLayer (dispute/milestone workflows as a documented good fit): https://docs.genlayer.com/developers/intelligent-contracts/when-to-use-genlayer
