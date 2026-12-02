# R9 Insight Memo — Did Deliveries Get Slower in August?

All numbers below come from `hop.analytics.r9_mix_shift`, built from the gold star schema (`hop.analytics.fact_orders` joined to `hop.analytics.dim_date`); `avg_actual_minutes` is the average of `actual_minutes_past_promise` for delivered orders only, measured from the accepted event. Months are written as 2026-07 (July) and 2026-08 (August).

## Question

Did HungryHop deliveries get slower in 2026-08 compared with 2026-07 — and is the combined (all-classes) delivery-time number a fair way to judge that?

## Overall

Looking at both classes together, delivered orders fell slightly from 4,699 to 4,617, but the average actual delivery time jumped from **-0.11 minutes in 2026-07 to +1.62 minutes in 2026-08** — a rise of **+1.73 minutes**, moving from slightly-ahead-of-promise to about 1.6 minutes late. Read alone, that says August was dramatically worse.

## By delivery class

| delivery_class | 2026-07 delivered | 2026-07 avg min | 2026-08 delivered | 2026-08 avg min | change in avg min |
| --- | --- | --- | --- | --- | --- |
| instant | 934 (19.9% of delivered) | 1.45 | 2,480 (53.7% of delivered) | 2.21 | +0.76 |
| standard | 3,765 (80.1% of delivered) | -0.50 | 2,137 (46.3% of delivered) | 0.93 | +1.43 |

Both **instant** and **standard** did get slower in 2026-08 — but by +0.76 and +1.43 minutes respectively, each *less* than the +1.73 jump in the combined number.

## Why the overall number misleads

The overall average mixes two different effects: how fast each class actually ran, and **which class customers ordered**. The mix flipped between the months: standard went from 80.1% to 46.3% of delivered orders, while instant — the class that runs systematically slower (positive minutes) — more than doubled its share to 53.7%. Holding the 2026-07 mix constant, 2026-08's combined average would have been about **+1.18 minutes**; the actual +1.62 means roughly **+0.44 minutes (about a quarter of the +1.73 jump) comes from the mix shift toward instant, not from slower deliveries within either class**. This is Simpson's paradox: the combined number rises more than either of its parts, so judging August by the overall figure alone overstates how much courier performance deteriorated and hides the fact that the bigger operational change is *what customers ordered*.

## Recommendation

- Judge delivery performance **per delivery class** (or mix-adjusted), using `hop.analytics.r9_mix_shift`, not by the combined average alone; report the two class rows next to the overall KPI so the mix effect is always visible.
- The genuine within-class slowdown is still real and worth investigating — instant +0.76 and standard +1.43 minutes — likely August courier capacity or route-time changes rather than demand.
- Separately, confirm why the volume mix flipped (instant share 19.9% → 53.7%): a demand shift (e.g. a promotion) or a change in order classification. The mix drives cost and SLA exposure, so it should be monitored as its own signal.
