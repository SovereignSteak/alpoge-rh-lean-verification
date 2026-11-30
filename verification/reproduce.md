# Reproducing the checks

Use the versions below and a fresh work directory. The recorded local runs used FreeBSD 15.1 with 128 logical CPUs and approximately 448 GiB RAM. A complete source rebuild and two module replays can take substantially longer than checking the published export. Set concurrency to fit the available memory; individual compiler processes can consume several GiB.

## Published export: independent kernel and statement comparison

1. Install Lean 4.36.0. Clone `https://github.com/leanprover/con-leche` and check out `5dc36dc15b7bee891a02406b78a8ac816a47baad`. Run `lake build con-leche` there. The local FreeBSD build additionally set `moreLeanArgs := #["-j1"]`; no checker source was changed. The portability patches and upstream archive comparison are in this directory.
2. Download `https://math.mit.edu/~drew/grh/solution.ndjson.zst` and `https://math.mit.edu/~drew/grh/challenge.ndjson.zst`.
3. Decompress with `zstd -d --long=30 solution.ndjson.zst` and `zstd -d --long=27 challenge.ndjson.zst`. Allow at least 70 GB of disk space and about 50 GB of RAM for this checker, with additional headroom.
4. Verify the uncompressed SHA-256 values below using `sha256sum` (Linux), `sha256` (FreeBSD), or Python's `hashlib.file_digest`. Stop if either differs.

| File | SHA-256 |
| --- | --- |
| `solution.ndjson` | `5ea74b912147c5c93cc2b6d70cc727cf908df2f62ac6a20480a3fa02f6be244e` |
| `challenge.ndjson` | `bd484ac9886a96f26b1d9a7a59ebd45b7a70d102c015d4f31f9302bbdd6ab2b9` |
| `solution.ndjson.zst` | `61a8938ad5f5e57397c1c0e3b954916af546d9004ade01c3555744a681b05381` |

Then run, adapting the paths and worker count:

```sh
export LEAN_ABORT_ON_PANIC=1
/path/to/con-leche/.lake/build/bin/con-leche \
  --verified --jobs=64 --progress=5% \
  --compare /path/to/challenge.ndjson /path/to/solution.ndjson
```

Save stdout, stderr, the command, executable hash, elapsed time, and exit status. Exit 0 means acceptance; 1 is rejection, 2 is unsupported input, and 3 or a signal indicates an operational/internal failure. The successful comparison must identify all five headline targets, not just accept an unrelated export. Recheck the input hashes if they could have changed during the run.

For Lean's additional memory-corruption checks, run the Lean 4.36.0 `leanchecker-paranoid --from-export /path/to/solution.ndjson` executable and save its exit status and log. The FreeBSD build used the upstream `mimalloc_paranoid` and `initialize_minimal` targets followed by the `leanchecker-paranoid` link target. Its successful replay still needs the separate statement/axiom comparison.

The separate official Comparator invocation is in [local-2026-11-20.md](local-2026-11-20.md). On a supported Linux host, use the canonical sandboxed protocol from [the community verification repository](https://github.com/leanprover-community/riemann-hypothesis). The local FreeBSD run's `--inadvisably-no-sandbox` flag is an explicit limitation, not a substitute for that protocol.

The recorded local run also has a [terminal-result reader](../tools/audit_comparator_result.py). It observes the existing shell, Comparator, and native checker without changing them. It requires the complete success transcript and shell exit code 0, then rehashes both exports and checks the captured configuration, executables, and mapped shared libraries. Its [controls](comparator-result-controls.json) reject incomplete or contradictory transcripts, changed exports, and incorrect target/axiom configurations; the recorded local run later finished with an accepted receipt. This reader is pinned to this host's recorded checker and configuration. Another reproduction needs its own verified executable identities and exit receipt.

The observer writes `verification/comparator-result/identity.json`, `status.json`, and, after completion, `result.json` with the full log. A waiting status or passing reader control is not a Comparator verdict. Runtime-library and Lake hashes were captured during the active run, not at its original launch; the native checker hash is also tied to the earlier proof controls.

## Fresh source compilation and module replay

The original archive has SHA-256 `9631b4f020199e580ba86178cb56c6e9b09f690c2369a80dc4334aa93f49c7fc` and contains 175,187 Lean modules. Extract it into a fresh directory. Install Lean 4.33.1, keep the submitted dependency manifest, and obtain its pinned Mathlib/dependency artifacts with `lake exe cache get`. If needed, set `MATHLIB_CACHE_GET_URL=https://cache.mathlib.org/mathlib4`. This fetches the dependency cache; it does not count as building the submitted source.

Build [lean4lean](https://github.com/digama0/lean4lean) at commit `67f63b0c` with Lean 4.33.1. Its original package targets a release candidate, so apply the following configuration changes, as recorded in `lean4lean-67f63b0c.patch`:

- Set `lean-toolchain` to `leanprover/lean4:v4.33.1`.
- Replace the Batteries Git requirement with a local path to the source project's pinned `.lake/packages/batteries` checkout. Update its Lake manifest accordingly. The pinned Batteries revision is `4488d40d070b9700d4d5a6aa342f0d40c31b2a2d`.
- Copy `tools/CheckExact.lean` into the checker root and add a `[[lean_exe]]` with `name = "check-exact"` and `root = "CheckExact"`. Run `lake build check-exact` before starting the source inventory.

These changes add a narrow driver around the existing replay engines; they do not modify either kernel's checking rules. The included valid and invalid fixtures document a local control test, including lean4lean's error-reporting abort on the invalid fixture.

Run the scheduler with Python 3.11 or later:

```sh
python3 tools/verify_parallel.py \
  --source /absolute/path/to/lean \
  --toolchain /absolute/path/to/lean-4.33.1 \
  --checker /absolute/path/to/lean4lean/.lake/build/bin/check-exact \
  --run-dir /absolute/path/to/fresh-run \
  --jobs 32 --check-jobs 6 --memory-reserve-gib 80
```

On this FreeBSD host, a later execution segment prefixes the scheduler command with `proccontrol -m aslr -s disable`. This process-local setting lets Lean's requested module mapping addresses be honored and is inherited by its workers; the toolchain and checker binaries are unchanged. The run's execution-segment record distinguishes the earlier default segment. This is a recorded performance setting for the unsandboxed FreeBSD run, not a requirement for Linux reproduction.

The tested FreeBSD launcher is selected with `--launcher posix_spawn`. It launches the same compiler/checker arguments and preserves the source working directory, output redirection, signal exit codes, and process-local ASLR setting. Its FreeBSD implementation requires `close_range(..., CLOSE_RANGE_CLOEXEC)` to prevent descriptor inheritance. The default launcher remains Python's `subprocess` for portable reproduction. Memory monitoring reads the same FreeBSD kernel counters directly, avoiding an extra scheduler fork.

`--toolchain` is the installation prefix containing `bin/lean` and `lib/lean`. The runner prefers `bin/lean.real` if it exists, to bypass this host's earlier compiler wrapper. Use a new run directory on another machine. Receipt hashes and absolute paths prevent silently treating another run's files as local successes.

The scheduler inventories all submitted sources, checks that every source is in `Main`'s import closure, and builds them in dependency order into `RUN/lib`. It supplies the submitted Lake options directly to Lean. A representative direct build was byte-identical to a local Lake build; this is not a claim that every file was built through Lake.

Each new source module and every installed dependency/core module is replayed by Lean's native engine and lean4lean. The dependency inventory is a superset of what the submission imports. The run records source and artifact hashes, acceptance logs, exit statuses, and per-stage receipts. A default lean4lean deterministic fuel timeout is retried with higher fuel and both outcomes remain in the record. Other failures remain failures in this primary journal; the narrowly scoped duplicate-theorem retry below produces separate evidence.

`RUN/status.json` reports progress. `RUN/control.json` allows changing `jobs`, `check_jobs`, `memory_reserve_gib`, and `launch_batch` while running. The launch batch defaults to four and limits starts per scheduler iteration; the worker cap still bounds simultaneous processes. An earlier local dispatch trial used eight starts per iteration with an 80-worker cap and 140 GiB memory reserve; these are historical settings. On the original host, the active `guard_source_memory_v5.py` owns the control file. Edit its `runs/parallel/memory-guard-policy.json` instead of writing the owned control file directly. See the [local record](local-2026-11-21.md) and [current guard identity](performance/free-page-guard-v5/identity.json) for the settings. The retained policy enters recovery below 94 GiB free. During recovery it pauses launches below 98 GiB, permits two workers at 98–100 GiB and an optional four workers at 100–102 GiB, each with one start per scheduler iteration, permits eight workers from 102 GiB, and resumes the full cap at 112 GiB. The four-worker tier was retained after the [bounded trial and evidence audit](performance/middle-recovery-trial/evidence-audit.json); the [handover and policy record](performance/guard-v5-upgrade.json) identifies the current guard and preserves the earlier settings. Inspect `mode` and effective control, since `held: true` can mean limited recovery launches. Set `middle_recovery_jobs` to zero for V4 admission, or `recovery_jobs` to zero to disable all recovery tiers. `hold: true` always prevents launches. The memory reserve controls launches and cannot predict future growth of processes already running. A SIGTERM to the scheduler requests a drain: it stops launching jobs and waits for existing workers. The same command can resume the run if its recorded inputs are unchanged; do not edit the runner or checker during a run.

For a deliberate scheduler-only upgrade, first let the old runner drain and preserve its exact source. The new runner accepts `--previous-runner /path/to/preserved-old-runner.py` only when every other input-identity field is unchanged. `runner-upgrades.json` records both identities and the byte length and hash of the prior receipt journal; later receipts identify their runner version. The independent audit verifies this history. This mechanism does not authorize changing a compiler, checker, source manifest, or dependency manifest within the same run.

After completion, audit receipts and rehash the files:

```sh
python3 tools/audit_run.py /absolute/path/to/run --verify-files
```

A successful audit requires all source builds and both replay stages for every source and dependency. A progress audit exits 1 and explicitly reports incomplete coverage. Keep the raw receipts, logs, manifests, input identities, and final audit with the report.

The Encard `--retry-failed` run appended second failure receipts for 42 dependency modules already covered by the separate duplicate-private-theorem replay. The retry-aware auditor checks that each original failure receipt remains in the append-only journal, that the latest failure refers to the same artifact, and that the original failure log matches its recorded hash. The original duplicate logs are preserved under `duplicate-replay/original-logs/` because the retry may overwrite the live log. Keep those logs with a transferred run snapshot; do not replace the old receipts with the latest ones. The [auditor upgrade record](resource-deferrals/encard-fibre/auditor-upgrade.json) preserves the earlier auditor bytes used by the headline audit and the newer auditor identities used by the final file audit.

### Duplicate private theorem retries

The pinned lean4lean wrapper can report `constant has already been declared` when a private theorem is also present in an import. Do not discard that failure or treat it as a successful replay. The supplied `tools/CheckDuplicateTheorems.lean` replays the whole affected module with the same kernel, checking each duplicate's original proof under a fresh name after exact theorem-header comparison. It rejects other kinds of duplicate declaration.

Build this driver separately, using the same Lean 4.33.1 toolchain and pinned lean4lean checking-engine objects. The local build commands, linked-object hashes, and executable hash are recorded in `duplicate-replay-build.json`; `controls/duplicate-build.py` preserves the local build procedure and `controls/duplicate-environment.py` its environment. Adapt their absolute paths. On another platform, a separate checker checkout can instead add a Lake executable whose root is `CheckDuplicateTheorems`. Keep the checking implementation unchanged and create the same build-receipt fields from that machine's actual executable and linked objects. Run the supplied duplicate controls and valid/invalid module controls before using the new executable.

The separate retry orchestrator selects only recorded duplicate-name failures, verifies that their artifacts still match, hashes every module part before and after checking, and retains the original journal:

```sh
python3 tools/retry_duplicate_replays.py /absolute/path/to/run \
  --checker /absolute/path/to/check-duplicates \
  --build-receipt /absolute/path/to/duplicate-replay-build.json \
  --output-dir /absolute/path/to/run/duplicate-replay --jobs 4
```

Use a new output directory for each attempt. `audit_run.py` recognizes the canonical `RUN/duplicate-replay` evidence directory and validates its original failure references, module and engine identities, input hashes, acceptance logs, and terminal counts before counting any supplemental pass. Supplemental receipts may refer to an earlier scheduler identity only through a validated runner-only upgrade history with identical proof inputs and unchanged prior receipt journals. It reports the number of supplemental replays explicitly. A terminal primary status of `incomplete` can coexist with a complete combined audit only when these audited supplements close every missing replay and every other required receipt is present; a running source build still cannot pass the completion audit.

## Headline theorem and axiom audit

The supplied driver automates the statement bindings and direct axiom trace once all 175,187 submitted modules have successful fresh-build receipts:

```sh
python3 tools/run_headline_audit.py /absolute/path/to/run \
  --wait --minimum-available-gib 160 --minimum-free-gib 192
```

It watches the existing source scheduler without restarting it. Omit `--wait` to stop immediately if the initial source-build or memory requirement is not ready. It uses the recorded toolchain and dependency paths, rehashes the source/build evidence, and compiles the audit files into a separate `RUN/headline-audit/lib` directory. The local policy requires 160 GiB available and 192 GiB immediately free before starting the audit and before every stage; inactive pages do not satisfy the free-memory requirement. Each stage records its launch observation. These gates provide a margin, not a guarantee against later memory growth. It pins the audit inputs when launched and stops if they change. Preserve previous attempts and use `--output-dir` for a new attempt.

The driver requires five successful bindings, agreement between printed and directly traced axiom dependencies, and an environment axiom inventory matching the validated core fixture. Inspect `headline-audit/result.json`, `stages.json`, and the stage logs. Its `accepted: true` covers the headline statements and axioms; full module replay and export verdicts remain separate requirements. [The orchestration controls](headline-audit-controls.json) exercise actual valid and invalid Lean bindings, altered axiom reports, incomplete build receipts, artifact changes, and the live scheduler gate. These control fixtures do not verify the submitted `Main` theorem.

After the fresh build completes, compile `AuditTargets.lean` into the fresh output directory, then run the supplied `Check.lean` with `LEAN_PATH` pointing to that directory and the pinned dependency directories. Keep it isolated from any old partial source output. `Check.lean` binds all five submitted proofs to the explicit target predicates and prints their axioms. Require exit 0, all five target bindings, and only `propext`, `Quot.sound`, and `Classical.choice` in their axiom dependencies.

With that same fresh-build `LEAN_PATH`, also trace the stored kernel declarations directly:

```sh
lean -j1 --tstack=400000 --run tools/AuditAxioms.lean Main \
  riemannHypothesis riemannZeta_eq_zero_re \
  LFunction_ne_zero_of_half_lt_re LFunction_eq_zero_re \
  LFunction_eq_zero_re_of_isPrimitive
```

This tool does not consult the cached axiom environment extension. It traverses types, bodies, and inductive constructors from each target, rejects missing declarations or nonpermitted target axioms, and reports every axiom present in the imported environment with its module of origin. Require all five target results and `accepted: true`, and inspect the environment inventory for declarations outside `Init`. Its control tests are in `axiom-audit-controls.json`; those tests are not a completed audit of `Main`.

A full source verification claim needs this audit in addition to complete compilation and replay coverage. Checking the downloaded export is a separate result; reproducing its hash from a sandboxed local build/export remains a further provenance check.

## Dependency cache comparison

The original cache inventory helper and its launch environment are preserved in `cache-provenance/DumpCache.lean` and `cache-provenance/run-dump.py`; adapt their absolute paths to your checkout. Run the helper against the pinned Mathlib sources to compute the expected cache names. Do not infer those names from potentially stale installed `.trace` files. Download each expected archive from `https://cache.mathlib.org/mathlib4/f/`, and extract it with `leantar` into a separate, empty directory. Do not unpack over dependencies being used by an active verification.

Compare this separate extraction with the installed files and the run's frozen inventories:

```sh
python3 tools/audit_dependency_cache.py \
  --expected /path/to/expected.json --source /path/to/lean \
  --run-dir /path/to/run --downloads /path/to/fresh-archives \
  --restored /path/to/separate-extraction --output /path/to/cache-audit
```

This byte comparison exits 1 if any installed artifact differs from the official cache. The recorded run had ten such modules; preserve that result. For each differing module, the additional command below compares its stored declarations and imports across the public/server/private parts, without changing either version:

```sh
lean --run tools/CompareCacheDeclarations.lean \
  /path/to/installed/Module.olean /path/to/restored/Module.olean
```

The helper uses Lean 4.33.1. Require exit 0 and `accepted: true`; its comparison does not cover compiler IR or opaque environment-extension entries. The original receipts preserve both identical-file and changed-definition controls. This declaration comparison supplements the byte audit and does not convert differing bytes into a byte match.

## Compiled submission and official core comparisons

`tools/audit_published_artifacts.py` compares completed fresh builds with the pinned published `project-oleans.sha256` manifest. Supply `RUN`, `--published-manifest FILE`, and a new `--output-dir`. Inspect the number of compared builds and byte matches, not just the tool's exit status: its successful execution records an audit even when hashes differ. The recorded partial comparison found zero byte matches. Path and header probes are diagnostics only; never substitute edited artifacts into a proof check.

The official core reference came from the [Lean 4.33.1 Linux release](https://github.com/leanprover/lean4/releases/tag/v4.33.1), archive SHA-256 `890afd185370f85666025b883914ab4f4b339136f8c96167b69cfb62aecaf235`. Its download receipt and extracted-file inventory are in `official-core-comparison/`. Keep its `.olean`, `.olean.server`, and `.olean.private` files in a separate reference tree. The Linux binaries are not required for comparing the serialized declarations on this FreeBSD host.

`tools/compare_official_core.py` compares all 2,485 modules in that reference with the installed core inventory, using the unchanged `CompareCacheDeclarations.lean` compiled as a native executable. `controls/build-core-comparison.py` and `official-core-comparison-build.json` preserve this host's build procedure; adapt its absolute paths and platform linker flags on another machine. The comparator must pass the identical-file and changed-definition controls before the full comparison. Each module runs in a separate process, preserving imported-region lifetimes through comparison and serialization of its result. The driver hashes input files before and after use and retains every comparison log. Require the terminal result and inspect any mismatching modules; this does not establish equality of opaque environment extensions, compiler IR, or file bytes.

## Export the fully checked fresh source build

Build [lean4export](https://github.com/leanprover/lean4export) revision `15f6055e299ad5b89345e533cc2192f4cc00f659` with Lean 4.33.1 using `lake build lean4export`. The upstream source archive, build receipt and target inventory are under `export-reproduction/`. On another machine, generate a new build receipt with actual paths and executable hashes; do not reuse a FreeBSD binary identity. Adapt and run `controls/export-reproduction-controls.py` before the full export.

After the complete source replay and headline audit finish, run:

```sh
python3 tools/run_source_export.py /absolute/path/to/run \
  --build-receipt verification/export-reproduction/build.json \
  --controls verification/export-reproduction/controls.json \
  --targets verification/export-reproduction/export-targets.txt \
  --published-fingerprint verification/export-reproduction/published-fingerprint.json \
  --output-dir /absolute/path/to/run/source-export
```

The driver refuses an unfinished source run and requires at least 160 GiB available memory, 192 GiB immediately free memory, and 100 GiB free disk by default. Memory is checked before the module audit and again before export; inactive/reclaimable pages do not satisfy the immediately-free requirement. The memory options are `--minimum-available-gib` and `--minimum-free-gib`. Its `LEAN_PATH` contains the fresh output tree followed by pinned dependencies. It writes a separate `solution.ndjson` without altering the downloaded export. Complete module audits before and after the export verify source, artifact, companion-file and runtime hashes. The transfer archive excludes this large generated file but includes the result and evidence. Launch gates provide a margin; they do not guarantee that later allocations will fit.

Inspect `result.json` explicitly. `raw_byte_identical` means the entire file matches; `declaration_payload_byte_identical` compares every byte after the first metadata line. A local archive-built compiler has an empty Git stamp, so a payload match must not be reported as a raw file match. The tool does not edit or normalize either file. A successful payload comparison is still distinct from reproducing the community's Linux sandboxed build protocol. The completed local run has a [result receipt](export-reproduction/local-source-export-result/result.json) and [postflight audit](export-reproduction/local-source-export-result/postflight.json): the declaration payload matches byte for byte, while the raw files differ only in the Lean Git stamp.
