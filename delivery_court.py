# v0.1.0
# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

"""
DeliveryCourt — an agreed deliverable-adjudication Intelligent Contract.

THE PROBLEM
-----------
When a buyer hires a freelancer or seller online, the hardest question in the
deal is: "Was the work actually delivered as agreed?" Today that question is
answered by a platform's support team, by screenshots, or by simply trusting
one side. A normal (deterministic) smart contract cannot answer it at all,
because the evidence is a web page and the agreement is natural language.

WHAT THIS CONTRACT DOES
-----------------------
DeliveryCourt turns that judgment into a neutral, on-chain decision made by
GenLayer's validator consensus — not by the buyer, not by the seller, and not
by a single AI model:

  1. The BUYER registers a deal: the seller's address, a title, and a
     checklist of concrete delivery requirements (one per line).
  2. The SELLER submits a public delivery URL (a page showing the finished
     work: a delivered website, a document, a design preview, ...).
  3. ANYONE calls `judge_delivery`. Every validator independently fetches the
     live delivery page and uses an LLM to score each requirement met /
     not met. The verdict is RELEASE only if ALL requirements are met,
     otherwise REJECT. The per-requirement checklist and a short summary are
     stored on-chain as a permanent, public record both sides can point to.

CONSENSUS DESIGN (Equivalence Principle)
----------------------------------------
Judgment uses a custom leader/validator pair via `gl.vm.run_nondet_unsafe`,
following the "partial field matching" pattern from the GenLayer docs:

  * The leader fetches the page, asks an LLM for a strict JSON verdict
    (a boolean checklist + a free-text summary), and proposes it.
  * Each validator INDEPENDENTLY re-fetches the page and re-runs the same
    judgment, then compares ONLY the decision field — the boolean checklist.
    The summary is analysis, not decision: two honest judges word it
    differently, so it is deliberately never compared.
  * Errors are classified, not blindly agreed on (see `judge_delivery`):
    a delivery page that is unreachable for everyone is a fact, so matching
    DELIVERY_UNREACHABLE errors are agreed; a malformed LLM answer is one
    node's failure, so validators disagree and force a leader rotation.

SCOPE
-----
This contract records verdicts; it deliberately does NOT hold or move funds.
It is the adjudication primitive: an escrow contract, a marketplace, or a
frontend can read the on-chain verdict and act on it. (Paying native GEN out
to an external wallet goes through the EVM ghost-contract interface, which is
a separate concern from judging.) It is an agreed arbitration primitive for
the two parties — not a legal court.
"""

from dataclasses import dataclass

from genlayer import *

# ---------------------------------------------------------------------------
# Input caps. Every caller-supplied string ends up inside an LLM prompt that
# every validator must run; unbounded inputs would make consensus rounds slow
# and expensive, so all inputs are capped at deal-creation / delivery time.
# ---------------------------------------------------------------------------
MAX_TITLE_CHARS = 120
MAX_REQUIREMENTS = 8
MAX_REQUIREMENT_CHARS = 200
MAX_URL_CHARS = 500
MAX_PAGE_CHARS = 6000  # delivery-page text fed to the judging LLM
MAX_SUMMARY_CHARS = 400

# Deal lifecycle statuses.
STATUS_OPEN = "OPEN"            # created, waiting for a delivery
STATUS_DELIVERED = "DELIVERED"  # delivery URL submitted, waiting for judgment
STATUS_RELEASE = "RELEASE"      # judged: every requirement met
STATUS_REJECT = "REJECT"        # judged: at least one requirement not met
STATUS_CANCELLED = "CANCELLED"  # buyer cancelled before any delivery


@allow_storage
@dataclass
class Deal:
    """One registered deal. Only scalar fields are stored, on purpose:
    the requirements checklist travels as one newline-joined string and the
    judgment checklist as one "1,0,1"-style string, so the storage layout
    stays simple, fully specified, and easy for any frontend to decode."""

    buyer: Address
    seller: Address
    title: str
    requirements: str  # one requirement per line
    delivery_url: str
    status: str
    checks: str        # e.g. "1,0,1" — one flag per requirement; "" until judged
    met_count: u256
    total_count: u256
    summary: str


class DeliveryCourt(gl.Contract):
    deal_count: u256
    deals: TreeMap[u256, Deal]

    def __init__(self):
        self.deal_count = u256(0)

    # ------------------------------------------------------------------
    # Internal helpers (deterministic)
    # ------------------------------------------------------------------

    def _get_deal(self, deal_id: u256) -> Deal:
        if deal_id not in self.deals:
            raise gl.vm.UserError("Deal not found")
        return self.deals[deal_id]

    def _updated(
        self,
        deal: Deal,
        status: str = None,
        delivery_url: str = None,
        checks: str = None,
        met_count: u256 = None,
        summary: str = None,
    ) -> Deal:
        """Return a fresh Deal record with the given fields replaced.

        Updates are written by storing a complete new record instead of
        mutating a stored record field by field: every state transition is
        then a single, explicit, consensus-agreed write."""
        return Deal(
            buyer=deal.buyer,
            seller=deal.seller,
            title=deal.title,
            requirements=deal.requirements,
            delivery_url=deal.delivery_url if delivery_url is None else delivery_url,
            status=deal.status if status is None else status,
            checks=deal.checks if checks is None else checks,
            met_count=deal.met_count if met_count is None else met_count,
            total_count=deal.total_count,
            summary=deal.summary if summary is None else summary,
        )

    # ------------------------------------------------------------------
    # Write methods
    # ------------------------------------------------------------------

    @gl.public.write
    def create_deal(self, seller: str, title: str, requirements: str) -> u256:
        """Register a new deal. The caller becomes the buyer.

        `requirements` is a plain-text checklist, ONE requirement per line.
        Write requirements that can be checked on a web page, e.g.
        "Landing page shows the company logo and a contact form" — vague
        items ("good quality work") cannot be judged fairly by anyone.
        Returns the new deal id (ids are sequential, starting at 1)."""
        buyer = gl.message.sender_address
        seller_address = Address(seller)
        if seller_address == buyer:
            raise gl.vm.UserError("Buyer and seller must be different accounts")

        clean_title = title.strip()
        if len(clean_title) == 0 or len(clean_title) > MAX_TITLE_CHARS:
            raise gl.vm.UserError("Title must be 1-120 characters")

        items = [line.strip() for line in requirements.split("\n")]
        items = [item for item in items if item != ""]
        if len(items) == 0 or len(items) > MAX_REQUIREMENTS:
            raise gl.vm.UserError("Provide between 1 and 8 requirements, one per line")
        for item in items:
            if len(item) > MAX_REQUIREMENT_CHARS:
                raise gl.vm.UserError("Each requirement must be at most 200 characters")

        self.deal_count += u256(1)
        deal_id = self.deal_count
        self.deals[deal_id] = Deal(
            buyer=buyer,
            seller=seller_address,
            title=clean_title,
            requirements="\n".join(items),
            delivery_url="",
            status=STATUS_OPEN,
            checks="",
            met_count=u256(0),
            total_count=u256(len(items)),
            summary="",
        )
        return deal_id

    @gl.public.write
    def submit_delivery(self, deal_id: u256, delivery_url: str) -> None:
        """Submit (or, before judgment, replace) the delivery page URL.
        Only the deal's seller can do this. The page must be publicly
        reachable — every validator will fetch it independently."""
        deal = self._get_deal(deal_id)
        if gl.message.sender_address != deal.seller:
            raise gl.vm.UserError("Only the seller can submit a delivery")
        if deal.status != STATUS_OPEN and deal.status != STATUS_DELIVERED:
            raise gl.vm.UserError("This deal can no longer accept a delivery")

        url = delivery_url.strip()
        if not (url.startswith("https://") or url.startswith("http://")):
            raise gl.vm.UserError("Delivery must be a public http(s) URL")
        if len(url) > MAX_URL_CHARS:
            raise gl.vm.UserError("Delivery URL is too long")

        self.deals[deal_id] = self._updated(
            deal, status=STATUS_DELIVERED, delivery_url=url
        )

    @gl.public.write
    def judge_delivery(self, deal_id: u256) -> str:
        """Judge the delivery against the agreed requirements and record the
        verdict on-chain. Anyone may call this — the caller does not decide
        anything; the validator consensus does.

        Returns "RELEASE" (all requirements met) or "REJECT".
        If the delivery page cannot be fetched at all, the transaction fails
        with a DELIVERY_UNREACHABLE user error and the deal stays DELIVERED,
        so it can be judged again later."""
        deal = self._get_deal(deal_id)
        if deal.status != STATUS_DELIVERED:
            raise gl.vm.UserError("Only a delivered deal can be judged")

        # Copy everything the non-deterministic block needs into plain local
        # values first: storage is not accessible inside nondet blocks.
        title = deal.title
        requirement_items = deal.requirements.split("\n")
        total = len(requirement_items)
        delivery_url = deal.delivery_url

        def judge() -> dict:
            """Fetch the delivery page and score every requirement with an
            LLM. Runs identically on the leader and on every validator."""
            page_text = gl.nondet.web.render(delivery_url, mode="text")
            if page_text is None or len(page_text.strip()) < 50:
                raise gl.vm.UserError("DELIVERY_UNREACHABLE")

            numbered = "\n".join(
                f"{i + 1}. {item}" for i, item in enumerate(requirement_items)
            )
            prompt = f"""You are a strict, neutral delivery inspector for an online deal.

Deal: {title}

The seller agreed to deliver ALL of the following requirements:
{numbered}

Below is the text of the seller's delivery page. Judge ONLY from this page.
A requirement counts as met ONLY if the page clearly shows it was delivered.
If the page does not mention a requirement, or the evidence is ambiguous,
mark it as NOT met. Do not invent evidence.

DELIVERY PAGE TEXT:
{page_text[:MAX_PAGE_CHARS]}

Respond with a JSON object with exactly these keys:
- "checks": a list of exactly {total} booleans, one per requirement, in
  order (true = requirement clearly met, false = not met)
- "summary": one or two short sentences explaining the decision"""

            result = gl.nondet.exec_prompt(prompt, response_format="json")
            checks = result.get("checks") if isinstance(result, dict) else None
            if (
                not isinstance(checks, list)
                or len(checks) != total
                or not all(isinstance(c, bool) for c in checks)
            ):
                raise gl.vm.UserError("JUDGMENT_UNPARSEABLE")
            summary = result.get("summary", "")
            if not isinstance(summary, str):
                summary = str(summary)
            return {"checks": checks, "summary": summary[:MAX_SUMMARY_CHARS]}

        def leader_fn() -> dict:
            return judge()

        def validator_fn(leader_result: gl.vm.Result) -> bool:
            if not isinstance(leader_result, gl.vm.Return):
                # The leader errored. Agree ONLY if we hit the same external
                # failure — a delivery page that is down for everyone is a
                # fact about the world, and the agreed error leaves the deal
                # untouched so it can be re-judged. A malformed LLM answer
                # (JUDGMENT_UNPARSEABLE) is one node's failure: disagreeing
                # forces a leader rotation and a fresh attempt instead of
                # locking a broken judgment into state.
                leader_msg = (
                    leader_result.message
                    if hasattr(leader_result, "message")
                    else ""
                )
                if leader_msg != "DELIVERY_UNREACHABLE":
                    return False
                try:
                    judge()
                    return False  # leader failed but we succeeded — disagree
                except gl.vm.UserError as e:
                    return str(e) == "DELIVERY_UNREACHABLE"
                except Exception:
                    return False

            leader_data = leader_result.calldata
            if not isinstance(leader_data, dict):
                return False
            leader_checks = leader_data.get("checks")
            if not isinstance(leader_checks, list) or len(leader_checks) != total:
                return False

            # Independent verification: fetch the page and judge it ourselves,
            # then compare ONLY the decision field — the per-requirement
            # checklist. The summary is never compared (see module docstring).
            try:
                own = judge()
            except Exception:
                return False
            return own["checks"] == leader_checks

        agreed = gl.vm.run_nondet_unsafe(leader_fn, validator_fn)

        # Deterministic part: derive the verdict from the AGREED checklist
        # and write state only now, after consensus.
        checks = agreed["checks"]
        met = 0
        for c in checks:
            if c:
                met += 1
        verdict = STATUS_RELEASE if met == total else STATUS_REJECT
        self.deals[deal_id] = self._updated(
            deal,
            status=verdict,
            checks=",".join("1" if c else "0" for c in checks),
            met_count=u256(met),
            summary=agreed["summary"],
        )
        return verdict

    @gl.public.write
    def cancel_deal(self, deal_id: u256) -> None:
        """Cancel a deal that has no delivery yet. Only the buyer, and only
        while the deal is still OPEN."""
        deal = self._get_deal(deal_id)
        if gl.message.sender_address != deal.buyer:
            raise gl.vm.UserError("Only the buyer can cancel this deal")
        if deal.status != STATUS_OPEN:
            raise gl.vm.UserError("Only an open deal with no delivery can be cancelled")
        self.deals[deal_id] = self._updated(deal, status=STATUS_CANCELLED)

    # ------------------------------------------------------------------
    # View methods
    # ------------------------------------------------------------------

    @gl.public.view
    def get_deal_count(self) -> u256:
        """Total number of deals ever created. Deal ids run 1..deal_count,
        so a frontend can enumerate every deal with `get_deal`."""
        return self.deal_count

    @gl.public.view
    def get_deal(self, deal_id: u256) -> dict:
        """Full public record of one deal, including the verdict, the
        per-requirement checklist ("checks", e.g. "1,0,1" in the same order
        as the requirements), and the judges' summary once judged."""
        deal = self._get_deal(deal_id)
        return {
            "buyer": str(deal.buyer),
            "seller": str(deal.seller),
            "title": deal.title,
            "requirements": deal.requirements,
            "delivery_url": deal.delivery_url,
            "status": deal.status,
            "checks": deal.checks,
            "met_count": deal.met_count,
            "total_count": deal.total_count,
            "summary": deal.summary,
        }
