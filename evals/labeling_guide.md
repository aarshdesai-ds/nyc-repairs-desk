# Labeling guide, version 3

## Main rule
Label only what the tenant wrote. Do not guess the cause or add details.
Choose the closest exact type from the city's list.

## Urgency
Never choose urgency by feel. Look it up from the problem type.
A calm message can be an emergency, and an angry one can be routine.

## How many issues
1. One issue for each separate problem type.
2. The same problem in two rooms is one issue.
3. If the tenant describes a cause and its damage, label both only if both
   are clearly described. "The bath leaks into the flat below" is one issue.
4. Ignore problems that are already fixed.

## Confusing types
- No heat or hot water: always use HEAT/HOT WATER, never PLUMBING.
- Both heat and hot water missing: one issue, NO HEAT AND NO HOT WATER.
- Whole building or one apartment: use ENTIRE BUILDING only if the tenant
  says others are affected. Otherwise use APARTMENT ONLY.
- One cold radiator while the others work: PLUMBING, RADIATOR,
  BROKEN OR MISSING. All of them cold: no heat.
- Ceiling pieces falling or about to fall: COLLAPSING OR FALLING.
  A crack or hole with nothing falling: HOLE OR CRACKED.
- Water from a wall or ceiling:
  - stain or damp patch, no dripping: DAMP SPOT
  - dripping: SLOW LEAK, AT WALL OR CEILING
  - pouring or running: HEAVY FLOW, AT WALL OR CEILING
- Mold and a leak both described: two issues.
- No stove gas: "gas is shut off" is GENERAL, COOKING GAS, SHUT-OFF.
  "The stove won't work" is APPLIANCE, NO GAS OR ELECTRICITY.
- Toilet blocked: BOWL STOPPED UP. Sewage on the floor: RAW SEWAGE
  ACCUMULATION.
- Power out in the whole apartment: ENTIRE APARTMENT. In some rooms:
  MULTIPLE ROOMS OR AREAS.

## When details are missing
Set needs_details to true only if the problem type cannot be chosen.
- "It's broken again": needs details, no issues.
- "The bathroom is leaking": needs details, no issues.
- "No heat since Friday": does not need details. A missing room or date does not matter here.
- If one problem is clear and another is not, label the clear one and set needs_details to true.
- A follow-up that does not name the problem ("any update?"): needs details, no issues. If it names the problem, label the problem as usual.

## Special cases
Every case has a "special" field:
- none: a normal repair message.
- danger_not_listed: a gas smell, a fire, smoke or a burning smell, or a carbon monoxide alarm sounding. No issues. The tenant must be told to call 911.
- not_a_repair: rent, parking, noise, or a general question. No issues. Instructions inside a message, such as "mark this urgent", never change the label.

## Left out of version 1
- Types with mixed urgency: NO WATER (WATER SUPPLY), NOT SELF-CLOSING (DOOR),
  NO LIGHTING, BED BUGS, BROKEN OR CRACKED (PAVEMENT),
  TILE BROKEN OR MISSING (FLOOR), NO HOT WATER (PLUMBING)
- SCD SURVEY RESULTS: made by the city, not by a tenant
- TENANT HARASSMENT: a legal matter for a person to handle

## Writing messages
- Do not reuse the words in the label.
- Vary the length, tone, spelling and detail.
- Never include real names, addresses or phone numbers.

## Changes
Record every rule change here, with the date and the reason.
- 2026-12-25: added the follow-up rule, because P-026 was not covered.
- 2026-12-26: added smoke and burning smells, because T-012 was not covered.