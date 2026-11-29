# MAIN-290 and MAIN-291 — Grouped record filtering

Implemented November 29, 2026 in the Fall26 checkout on pre-prod. Fetched both remote pre-prod branches before implementation; neither had new commits.

## MAIN-290 — Controls

Added a category matching selector (OR/any by default, AND/all), original-owner and incoming-sharer dropdowns, and a readable grouped search summary. Every control resets pagination. Clear filters restores OR and clears person selections. Refresh keeps the selections. Person choices come from the currently accessible record catalog and use stable IDs, with short IDs displayed to distinguish names. Unavailable selections remain restrictive after refresh.

## MAIN-291 — Matching

Category conditions form one group, combined with all other active conditions using AND. Supported examples include `(Lab results) AND Shared by X` and `(Vitals and measurements OR Lab results) AND Owned by X`. In category AND mode a record must carry every selected category. Zero categories imposes no category restriction. Existing aliases, custom tags, sorting and paging remain supported.

Interpretation: Owned by means the original owner identified in the accessible catalog. Shared by identifies the owner of an incoming shared record, as supported by current grants. The meeting's Tests example uses the existing Lab results category; a broader Tests category was not defined. These controls filter the existing authorized catalog, with access enforcement still performed by the API.

## Validation

- 45 frontend tests passed, including six new regressions for both meeting examples, AND matching, exact person IDs despite duplicate names, conflicting filters, empty selections, aliases/custom tags, authorized-input scope, input preservation and paging.
- TypeScript, lint of changed files, production build and whitespace checks passed.
- Browser tested the normal Records page against an isolated synthetic API: Labs AND Shared by Alex returned two records; Labs OR Vitals AND Owned by Alex returned three; category AND returned one. Refresh retained the selection and Clear filters restored five records and default OR mode.
- Saved screenshot at evidence/main290-and-filters.png. Temporary servers and browser tab were closed after testing.
- Browser evidence uses synthetic data; live authenticated backend and Epic integrations were not exercised in this change.
