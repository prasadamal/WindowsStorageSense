"""
Smart Collections: sort documents into everyday groups (Bills, Tax, IDs, Travel,
Medical...) without moving a single file.

``classify_document(name, text)`` is a pure function. It reads the file name and
the start of the document's text, scores each collection by phrases and ID
patterns it finds, and returns the best matches. The rules are plain lists
below, so anyone can read and improve them. Nothing here uses the network or a
model.

It also notices *kinds* of sensitive numbers (PAN, Aadhaar, card) so the app can
later suggest protecting those files. **The numbers themselves are never kept**:
only the kind ("aadhaar") is stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

TAGGER_VERSION = 2   # 2: also finds expiry / due dates
MAX_TEXT_CHARS = 8000        # only the start of a document decides its group
MIN_SCORE = 3.0
MAX_COLLECTIONS = 3
NAME_WEIGHT = 3.0
TEXT_WEIGHT = 1.0
TEXT_CAP_PER_PHRASE = 2      # a phrase repeated many times counts at most twice


@dataclass(frozen=True)
class CollectionDef:
    name: str
    emoji: str
    phrases: tuple[str, ...]
    # Regexes on the original text for strong signals (id formats).
    patterns: tuple[str, ...] = ()
    description: str = ""


COLLECTIONS: tuple[CollectionDef, ...] = (
    CollectionDef("Bills & Receipts", "🧾", (
        "invoice", "receipt", "bill", "tax invoice", "amount due", "due date", "total amount",
        "payment received", "gst", "order id", "order number", "paid", "electricity", "water bill",
        "broadband", "recharge", "subtotal", "cgst", "sgst", "igst", "bill no", "invoice no",
        "invoice number", "utility", "tneb", "kseb", "bescom", "airtel", "jio", "vodafone", "bsnl",
    ), (r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b",),  # GSTIN
        "Invoices, receipts and utility bills"),
    CollectionDef("Tax", "📑", (
        "income tax", "itr", "form 16", "form 26as", "tds", "assessment year", "financial year",
        "tax return", "advance tax", "gstr", "pan", "challan", "income tax department", "tax deducted",
        "26as", "ais", "taxable income", "80c", "refund",
    ), (), "Income tax, ITR, Form 16, GST returns"),
    CollectionDef("IDs & Certificates", "🪪", (
        "aadhaar", "aadhar", "uidai", "unique identification", "permanent account number",
        "passport", "voter id", "election commission", "driving licence", "driving license",
        "date of birth", "birth certificate", "domicile", "caste certificate", "ration card",
        "republic of india", "government of india", "identity card", "id card", "epic",
    ), (), "Aadhaar, PAN, passport, licence, certificates"),
    CollectionDef("Money & Bank", "🏦", (
        "bank statement", "account statement", "statement of account", "ifsc", "account number",
        "passbook", "credit card", "debit card", "loan", "emi", "mutual fund", "demat", "sip",
        "fixed deposit", "closing balance", "opening balance", "transaction", "upi", "hdfc", "sbi",
        "icici", "axis bank", "kotak", "folio", "nav", "credit limit", "interest rate",
    ), (r"\b[A-Z]{4}0[A-Z0-9]{6}\b",),  # IFSC
        "Bank statements, loans, cards, investments"),
    CollectionDef("Insurance", "🛡️", (
        "insurance", "policy number", "policy no", "sum insured", "premium", "insured", "nominee",
        "claim", "coverage", "lic", "term plan", "health insurance", "motor insurance", "renewal notice",
        "policy schedule", "cashless", "irdai", "star health", "tata aig", "bajaj allianz",
    ), (), "Health, life, motor and home policies"),
    CollectionDef("Travel", "✈️", (
        "boarding pass", "e-ticket", "eticket", "pnr", "irctc", "train", "flight", "airline",
        "hotel booking", "booking confirmation", "itinerary", "check-in", "check in", "check-out",
        "visa", "departure", "arrival", "seat", "coach", "berth", "makemytrip", "goibibo", "redbus",
        "indigo", "air india", "vistara", "airbnb", "booking.com", "reservation",
    ), (r"\bPNR\D{0,8}\d{10}\b",), "Tickets, bookings, visas and itineraries"),
    CollectionDef("Medical", "🩺", (
        "prescription", "discharge summary", "lab report", "blood test", "diagnosis", "patient",
        "doctor", "dr.", "hospital", "clinic", "medicine", "tablet", "mg", "dosage", "radiology",
        "x-ray", "mri", "ct scan", "ecg", "pathology", "vaccination", "vaccine", "certificate of vaccination",
        "apollo", "fortis", "medical report", "rx", "haemoglobin", "hemoglobin",
    ), (), "Prescriptions, lab reports, vaccination, hospital papers"),
    CollectionDef("Education", "🎓", (
        "marksheet", "mark sheet", "grade card", "transcript", "degree certificate", "provisional certificate",
        "university", "semester", "cgpa", "sgpa", "hall ticket", "admit card", "syllabus", "assignment",
        "school", "college", "fee receipt", "tuition", "scholarship", "board of", "cbse", "icse",
        "result", "roll number", "register number", "enrolment", "course", "certificate of completion",
    ), (), "Marksheets, certificates, fees, study material"),
    CollectionDef("Work & Career", "💼", (
        "resume", "curriculum vitae", "cv", "offer letter", "appointment letter", "relieving letter",
        "experience letter", "salary slip", "payslip", "pay slip", "salary certificate", "employee id",
        "joining", "cover letter", "reference", "performance review", "appraisal", "ctc", "employer",
        "form 12ba", "provident fund", "epf", "uan", "gratuity", "internship",
    ), (), "Resumes, offer letters, payslips, EPF"),
    CollectionDef("Home & Property", "🏠", (
        "rent agreement", "rental agreement", "lease", "landlord", "tenant", "sale deed", "property tax",
        "agreement to sell", "registration", "sub-registrar", "stamp paper", "encumbrance", "khata",
        "patta", "survey number", "society", "maintenance", "apartment", "flat", "possession",
        "home loan", "mortgage", "tenancy", "deposit", "rent receipt", "land tax", "plot", "builder",
    ), (), "Rent, lease, sale deeds, property papers"),
    CollectionDef("Warranty & Manuals", "🔧", (
        "warranty", "guarantee", "user manual", "owner's manual", "installation guide", "serial number",
        "model number", "service centre", "service center", "amc", "extended warranty", "purchase date",
        "quick start guide", "product registration", "imei",
    ), (), "Warranty cards, manuals, product papers"),
    CollectionDef("Vehicle", "🚗", (
        "registration certificate", "rc book", "vehicle", "driving licence", "pollution", "puc",
        "chassis", "engine number", "challan", "fastag", "motor", "two wheeler", "four wheeler",
        "insurance policy motor", "parivahan", "road tax", "service history",
    ), (r"\b[A-Z]{2}\s?\d{1,2}\s?[A-Z]{1,3}\s?\d{4}\b",), "RC, licence, PUC, vehicle papers"),
    CollectionDef("Legal & Government", "⚖️", (
        "affidavit", "power of attorney", "notary", "stamp duty", "court", "petition", "legal notice",
        "will", "gazette", "government order", "tribunal", "advocate", "plaintiff", "defendant",
        "undertaking", "indemnity", "rti", "application form", "certificate", "no objection",
    ), (), "Affidavits, notices, applications"),
    CollectionDef("Screenshots & Photos", "🖼️", (
        "screenshot", "screen shot", "whatsapp image", "img", "dsc", "photo", "pxl", "snapshot",
    ), (), "Screenshots and camera photos"),
)

_BY_NAME = {c.name: c for c in COLLECTIONS}
_NAME_NORM = re.compile(r"[\W_]+", re.UNICODE)


def _norm(text: str) -> str:
    return " " + _NAME_NORM.sub(" ", text.casefold()).strip() + " "


_PHRASE_RX: dict[str, re.Pattern] = {}


def _phrase_rx(phrase: str) -> re.Pattern:
    rx = _PHRASE_RX.get(phrase)
    if rx is None:
        rx = _PHRASE_RX[phrase] = re.compile(r"(?<!\w)" + re.escape(_NAME_NORM.sub(" ", phrase.casefold()).strip()) + r"(?!\w)")
    return rx


# ---------------------------------------------------------------------------
# Sensitive numbers (kinds only)
# ---------------------------------------------------------------------------

_PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
# Exactly three groups of four digits, standing alone (not a slice of a longer number such as a card).
_AADHAAR = re.compile(r"(?<!\d)(?<!\d[ -])([2-9]\d{3})[ -]?(\d{4})[ -]?(\d{4})(?![ -]?\d)")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
      [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
      [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
      [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
      [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
      [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]


def verhoeff_valid(number: str) -> bool:
    """Aadhaar numbers end in a Verhoeff check digit; random 12-digit numbers rarely pass."""
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def luhn_valid(number: str) -> bool:
    total, alt = 0, False
    for ch in reversed(number):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def sensitive_kinds(text: str) -> list[str]:
    """Kinds of sensitive numbers present: 'pan', 'aadhaar', 'card'. Never the numbers."""
    kinds = []
    if _PAN.search(text):
        kinds.append("pan")
    for m in _AADHAAR.finditer(text):
        if verhoeff_valid("".join(m.groups())):
            kinds.append("aadhaar")
            break
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and luhn_valid(digits) and len(set(digits)) > 3:
            kinds.append("card")
            break
    return kinds


SENSITIVE_LABELS = {"pan": "PAN number", "aadhaar": "Aadhaar number", "card": "card number"}


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

@dataclass
class DocTags:
    collections: list[tuple[str, float]] = field(default_factory=list)   # best first
    sensitive: list[str] = field(default_factory=list)

    @property
    def primary(self) -> Optional[str]:
        return self.collections[0][0] if self.collections else None


def classify_document(name: str, text: str = "") -> DocTags:
    name_n = _norm(name.rsplit(".", 1)[0] if "." in name else name)
    body = text[:MAX_TEXT_CHARS]
    body_n = _norm(body)
    scores: dict[str, float] = {}
    for c in COLLECTIONS:
        score = 0.0
        for phrase in c.phrases:
            rx = _phrase_rx(phrase)
            if rx.search(name_n):
                score += NAME_WEIGHT
            if body_n:
                hits = len(rx.findall(body_n))
                if hits:
                    score += TEXT_WEIGHT * min(hits, TEXT_CAP_PER_PHRASE)
        for pattern in c.patterns:
            if body and re.search(pattern, body):
                score += 4.0
        if score:
            scores[c.name] = score
    # Photos and screenshots are only decided by name; text rules must not hijack them.
    ranked = sorted(((n, s) for n, s in scores.items() if s >= MIN_SCORE), key=lambda x: (-x[1], x[0]))
    kinds = sensitive_kinds(body)
    tags = DocTags(collections=ranked[:MAX_COLLECTIONS], sensitive=kinds)
    if "aadhaar" in kinds and not any(n == "IDs & Certificates" for n, _ in tags.collections):
        tags.collections = (tags.collections + [("IDs & Certificates", MIN_SCORE)])[:MAX_COLLECTIONS]
    if "pan" in kinds and not any(n in ("IDs & Certificates", "Tax") for n, _ in tags.collections):
        tags.collections = (tags.collections + [("IDs & Certificates", MIN_SCORE)])[:MAX_COLLECTIONS]
    return tags


def collection_info() -> list[dict]:
    return [{"name": c.name, "emoji": c.emoji, "description": c.description} for c in COLLECTIONS]


def known(name: str) -> bool:
    return name in _BY_NAME
