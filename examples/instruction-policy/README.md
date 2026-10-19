# Offline instruction-policy example

This fixture demonstrates an existing-candidate evaluation and review. Its check
verifies a specific instruction-policy requirement in `AGENTS.md`. It does not
execute a model or measure software-task performance.

The baseline has ordinary repository guidance but lacks a required verification
instruction. The candidate adds that instruction. The same small Python check
fails for the baseline and passes for the candidate. Source files and check argv
are identical; only the approved instruction file changes.

From the extracted Harness source root, `harness init --project
"$PWD/examples/instruction-policy/project" --json` proposes the same
`input_paths` and `protected_paths` as `config.json`. Preview the scope:

```bash
harness refine \
  --project "$PWD/examples/instruction-policy/project" \
  --task-file "$PWD/examples/instruction-policy/task.md" \
  --config "$PWD/examples/instruction-policy/config.json" \
  --dry-run --json
```

On a non-root Linux account whose sandbox probe succeeds, run the approved check:

```bash
harness evaluate \
  --project "$PWD/examples/instruction-policy/project" \
  --task-file "$PWD/examples/instruction-policy/task.md" \
  --config "$PWD/examples/instruction-policy/config.json" \
  --candidate-dir "$PWD/examples/instruction-policy/candidate" --json
```

An unavailable sandbox returns a typed error and cannot fall back to unrestricted
execution. Copy the returned run ID into your own terminal for review:

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Adoption and rollback are optional user actions and require the exact displayed
digest typed directly into the controlling terminal. After an adoption, the
baseline is changed; roll it back before expecting this fixture's original
baseline-failure comparison. An equal passing comparison is correctly ineligible.

Only `project/AGENTS.md` is an editable destination. Candidate input, task/config,
and run state stay outside the example project. Every check receives fresh copies
of the explicit inputs. No provider credentials or network are needed.
