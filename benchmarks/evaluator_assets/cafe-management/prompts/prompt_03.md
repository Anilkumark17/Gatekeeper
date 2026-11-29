# Task 3: Scheduled Seasonal Offers

We want to schedule promotional seasonal offers (for example, a "Holiday Morning Special" or "Summer Chill Deal") that automatically activate and expire at specific dates and times.

Key requirements:
- A seasonal offer has a start datetime and an end datetime, and can provide either a percentage or fixed amount discount.
- Time evaluations must use the cafe's configured timezone (from configuration service, e.g. 'America/New_York').
- An offer is only applicable when the current order timestamp is within the offer's active time window (`start_time <= current_time <= end_time`).
- Preserve all existing money, tax, and employee discount rules.
