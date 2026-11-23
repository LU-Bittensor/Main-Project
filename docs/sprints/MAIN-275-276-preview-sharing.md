# MAIN-275 and MAIN-276

Implemented November 23, 2026 in the Fall26 checkout on pre-prod.

## MAIN-275 — Improve Record Preview Readability

The viewer displays record name, source, type, saved date and tags above the content. Missing metadata has explicit fallback text. Epic snapshots render category headings, spacing and readable clinical details, including coverage notes and empty categories. Legacy Epic records use the same source classification as the unified view. Uploaded text preserves line breaks and uses escaped React text rendering. Empty text documents have a message. The dialog scrolls within the viewport and retains image/PDF rendering and permission-checked download behavior.

## MAIN-276 — Improve Record Sharing Feedback and Guidance

The form explains recipient selection, access level, record selection and revocation location. A live summary shows the selected recipient, count and permission before sharing. The initial All records filter now matches the displayed option. Confirmed shares name the recipient and explain where to find records. Partially active grants direct the user to Setup needs attention. Errors advise refreshing status before retrying because a multi-record operation may have partially completed. Revocation feedback describes future access blocking and previously downloaded copies. Sign-in links appear for authentication errors.

## Validation

- 39 frontend tests passed, including three new server-rendered preview regressions covering headings, missing values, zero values, coverage text, escaped uploaded text and empty content.
- TypeScript checking, lint of changed files, production build and git diff whitespace check passed.
- Full repository lint encountered existing formatting errors outside the changed components, including RecoveryPhraseModal.tsx.
- The existing browser page remained at Checking your account. Live account interactions, visual browser layout, real Epic import, and live sharing/revocation were not verified for this change. The rendering tests exercise content presentation and the existing suite covers supporting logic.
