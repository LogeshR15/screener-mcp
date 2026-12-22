"""
Rule-based classification of news headlines by event type and importance.

Keyword rules rather than a model: headlines are short and formulaic, the
rules are easy to audit and test, and it keeps ML out of the core install.
Rules are checked in order and the first match wins, so put specific events
(fraud, results) ahead of generic ones (a share-price move).
"""

import re

# (event_type, importance, pattern)
_RULES: list[tuple[str, str, re.Pattern]] = [
    ("regulatory_legal", "high", re.compile(
        r"\b(sebi|enforcement directorate|cbi|income tax (raid|search|department)|raids?|fraud|probe|"
        r"penalt(y|ies)|fined|show[- ]cause|insolvency|nclt|nclat|court|tribunal|lawsuit|litigation|ban(ned)?|"
        r"forensic audit|whistleblower|default(s|ed)?)\b", re.I)),
    ("results", "high", re.compile(
        r"\b(q[1-4](\s?fy\s?\d{2,4})?\s+(results?|earnings|profit|net profit|pat|revenue)|"
        r"(quarterly|annual|q[1-4]) (results?|earnings|numbers)|net profit|profit (rises|jumps|falls|drops|"
        r"declines|surges|slumps|up|down)|earnings (beat|miss)|beats? estimates|misses? estimates|"
        r"revenue (rises|grows|falls)|ebitda|pat (rises|falls|up|down))\b", re.I)),
    ("m_and_a", "high", re.compile(
        r"\b(acquir(e|es|ed|ing|sition)|merger|merge[sd]?|amalgamation|demerger|takeover|buys? (a )?stake|"
        r"sells? (its )?stake|stake sale|divest(s|ed|ment)?|open offer|joint venture|\bjv\b)\b", re.I)),
    ("management_change", "high", re.compile(
        r"\b(resign(s|ed|ation)?|steps? down|appoint(s|ed|ment)?|names? .{0,30}(ceo|cfo|md|chairman)|"
        r"new (ceo|cfo|md|chairman|chairperson)|(ceo|cfo|md|chairman|auditor) (quits|exits|resigns))\b", re.I)),
    ("credit_rating", "high", re.compile(
        r"\b(crisil|icra|care ratings|india ratings|moody'?s|fitch|s&p)\b.*\b(upgrade|downgrade|rating|outlook)|"
        r"\b(rating (upgrade|downgrade)|credit rating)\b", re.I)),
    ("broker_call", "medium", re.compile(
        r"\b(target price|price target|\btarget\b.{0,20}(₹|rs\.?|inr)|upgrades?|downgrades?|"
        r"\b(buy|sell|hold|accumulate|reduce|outperform|underperform|overweight|underweight)\b (rating|call)|"
        r"initiates? coverage|brokerages?)\b", re.I)),
    ("order_win", "medium", re.compile(
        r"\b(bags?|wins?|secures?|receives?|bagged|won|secured|received)\b.{0,40}\b(orders?|contracts?|"
        r"projects?|deal|loa|letter of award)\b|\border (worth|book|inflow|win)", re.I)),
    ("fund_raise", "medium", re.compile(
        r"\b(qip|rights issue|preferential (issue|allotment)|fund ?rais(e|ing)|raises? (₹|rs\.?|inr|\$)|"
        r"ncds?|bonds? issue|ipo|ofs|offer for sale|block deal)\b", re.I)),
    ("dividend_buyback", "medium", re.compile(
        r"\b(dividend|buyback|buy-back|bonus (issue|shares)|stock split|split|record date)\b", re.I)),
    ("capex_expansion", "medium", re.compile(
        r"\b(capex|capacity|new (plant|facility|unit)|expansion|commission(s|ed|ing)?|greenfield|brownfield|"
        r"invest(s|ment)? (₹|rs\.?|inr)|sets? up)\b", re.I)),
    ("stock_move", "low", re.compile(
        r"\b(shares?|stock|scrip)\b.{0,30}\b(jumps?|surges?|soars?|rall(y|ies)|gains?|rises?|climbs?|falls?|"
        r"drops?|slips?|slumps?|tanks?|plunges?|sinks?|declines?|hits? (52|upper|lower)|circuit)\b", re.I)),
]

EVENT_TYPES = [r[0] for r in _RULES] + ["other"]


def classify_headline(title: str) -> tuple[str, str]:
    """(event_type, importance) for one headline; ("other", "low") if no rule matches."""
    for event_type, importance, pattern in _RULES:
        if pattern.search(title or ""):
            return event_type, importance
    return "other", "low"
