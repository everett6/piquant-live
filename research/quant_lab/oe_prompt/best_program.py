# Your rewritten program here
"""The prompt the Pi's local model (LFM3 v2) gets each discovery round; OpenEvolve rewrites build_prompt."""
from typing import Any

from auto_discover import ALLOWED_FEATURES

# EVOLVE-BLOCK-START
def build_prompt(
    n_candidates: int,
    recent_feedback: list[str] | None = None,
    latency_profile: dict[str, Any] | None = None,
    focus: list[str] | None = None,
    evolve: str = "",
) -> str:
    # Rejection block: recent failures, paper-queued, tested
    fb_block = ""
    if recent_feedback:
        fb_block = (
            "\nReject these exact formulas and close variants (already tested or paper-queued):\n- "
            + "\n- ".join(recent_feedback[-10:])
        )

    # Latency context block
    lat_block = ""
    if latency_profile:
        rtt = latency_profile.get("measured_rtt_ms")
        rtt_txt = f"{rtt:.1f}ms" if isinstance(rtt, (int, float)) else "home-broadband (>25ms)"
        lat_block = (
            f"\nExecution latency context: measured venue RTT={rtt_txt}; compete strictly against "
            f"{latency_profile.get('compete_against')} with daily turnover <= {latency_profile.get('max_daily_turnover')} "
            f"(avg hold >= {latency_profile.get('min_hold_days')} days)."
        )

    # Focus block
    focus_block = (
        f"\nPrimary features for this round: {', '.join(focus)}.\n"
        if focus
        else ""
    )

    return (
        f"Generate exactly {n_candidates} distinct quantitative crypto daily alpha overlay expressions "
        f"as a JSON array of strings.\n"
        f"Allowed feature names ONLY: {', '.join(ALLOWED_FEATURES)}.\n"
        f"Allowed functions ONLY: abs(x), tanh(x), sign(x), sigmoid(x), clip(x,lo,hi), "
        f"where(cond,a,b), min(a,b), max(a,b), ema(x,span), roll_mean(x,win).\n"
        f"Allowed operators: + - * / < <= > >= & | ~.\n"
        f"Example valid expressions (format only):\n"
        f"- 0.875 - 1.5 * clip(dvol_z20, 0.0, 2.0)\n"
        f"- 0.875 + 1.0 * tanh(ema(stable_flow_21d, 5)) - 2.0 * max(btc_vpin_1m - 0.5, 0.0)\n"
        f"The expression's value x sets the book's size to 0.40 + 0.85*sigmoid(x): x=0.875 keeps it at 1.00x, "
        f"x=0 cuts it to 0.825x, x=3 gives 1.21x, x=-3 gives 0.44x. Center it near 0.875 and move away only "
        f"when the inputs say so: an expression that sits near 0 just shrinks the book and fails the return "
        f"hurdle, and a constant shift earns nothing because only timing is scored.\n"
        f"Goal: low-turnover, fee-efficient daily overlay that sizes the book's position. The book already "
        f"trades BTC/ETH trend (moving averages, past returns), and a signal that mostly tracks trend is rejected "
        f"untested, so use information trend does not carry: flows, positioning, volatility structure, "
        f"cross-asset moves, microstructure. Keep expressions concise (<160 chars).\n"
        f"At least half of the returned expressions should incorporate orthogonal multi-modal features "
        f"(btc_vrp, dvol_z20, btc_fund_z20, fund_spread_be, stable_flow_21d, alt_breadth_20d, "
        f"btc_rv_1m_ann, btc_jump_ratio, btc_vpin_1m, qqq_ret21, uup_ret21) alongside trend/spread features. "
        f"Fed inputs: ust2y_chg_21d (the 2-year Treasury yield's change over ~a month, in points: negative when "
        f"markets price more Fed cuts) and fed_rate_chg_91d (the Fed target's change over 91 days: negative after cuts)."
        f"{lat_block}{fb_block}{evolve}{focus_block}\n"
        + f"Return ONLY a JSON array of {n_candidates} expression strings, nothing else."
    )
# EVOLVE-BLOCK-END