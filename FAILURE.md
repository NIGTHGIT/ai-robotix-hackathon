# Failure observed and mitigation

The original citation verifier used a similarity threshold (`>=0.90`) to accept a quote when it was not present in the source text. Replaying the old matcher with source `The observed result was 41 cases among 605 participants.` and fabricated quote `The observed result was 41 cases among 605 participant.` produced a 98.18% longest-match ratio, so the old verifier accepted it.

Mitigation: the verifier now normalizes case, PDF soft hyphens, line-break hyphenation, and whitespace, then requires the full normalized quote to be a substring of the indexed chunk. The near-match is rejected, removed from the dossier, and its claim is downgraded to `Cannot be assessed`. Regression: `test_verifier_rejects_approximate_quote_even_when_most_words_match`.
