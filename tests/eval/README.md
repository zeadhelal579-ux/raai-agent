# RAAI acceptance evaluation

Keep owner-labelled questions and expected evidence in a local workspace folder outside source control.
Record answer, expected document and locator, required sections, known conflicts, and whether to
abstain for each case. Use the same fixed snapshot and settings across model comparisons.

1. Choose at least five approved documents that represent the target formats and source scopes.
2. Run the planned 20 cases through Library search and Chat. Record evidence recall at 10, citation
   location correctness, numeric correctness, required-section coverage, and correct abstentions.
3. Repeat critical cases using a separate evaluation set after changing prompts or runtime settings.
4. Record digest, runtime version, context, elapsed time, and peak GPU and RAM separately.
5. Compare against section 16 of the implementation plan before allowing external use of answers.

Run the local smoke harness from the project root with a JSON array of cases. Each needs an `id`,
`question`, unique `document_contains` match, and exact `locator`. Optional fields include
`scope_document`, `run_model`, `expected_number`, and `word_limit`.

    ..venvScriptspython.exe testsevalsmoke.py path	ocases.json

Add `--model` while the local Ollama runtime is available to test generation for cases marked
`run_model`. Add `--include-staged` to test pending source revisions in the disposable database copy.

