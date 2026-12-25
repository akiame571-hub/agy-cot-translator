"""Curated long-tail technical thinking sentences for Stage 2 full-scale training."""

from __future__ import annotations

_DOMAIN_SPECS: list[tuple[str, list[tuple[list[str], list[str]]]]] = [
    (
        "math/numerical",
        [
            (
                [
                    "Let us check whether norm equivalence holds between",
                    "We should verify if norm equivalence bounds the error in",
                    "First inspect how norm equivalence affects the convergence proof for",
                    "Notice that norm equivalence gives a tight upper bound on",
                    "I need to confirm whether norm equivalence applies directly to",
                    "Before simplifying, recall that norm equivalence links",
                ],
                [
                    "the 1-norm and infinity-norm on `$R^n$`.",
                    "the Frobenius norm and spectral norm in `solve_linear()`.",
                    "finite-dimensional vectors before checking the residual bound.",
                    "the induced matrix norm when estimating the condition number.",
                    "the discrete error vector across all grid steps.",
                ],
            ),
            (
                [
                    "Check whether the spectral radius stays strictly below one for",
                    "The iteration diverges whenever the spectral radius reaches one in",
                    "We must compute the dominant eigenvalue and spectral radius of",
                    "If the spectral radius shrinks after applying the preconditioner to",
                    "Verify the spectral radius bound analytically before coding",
                    "Let us inspect why the spectral radius grew unexpectedly in",
                ],
                [
                    "the Jacobi iteration matrix `$M^{-1}N$`.",
                    "the damped Gauss-Seidel update inside `iterate_solver()`.",
                    "the linearized system after one finite difference step.",
                    "the preconditioned residual operator with `--tol` set to `1e-8`.",
                    "the coupled stiffness matrix near the boundary condition.",
                ],
            ),
            (
                [
                    "The linear system looks ill-conditioned because the condition number of",
                    "Poor conditioning amplifies rounding errors whenever we invert",
                    "Let us check the conditioning and singular value spread of",
                    "Adding a diagonal preconditioner should improve the conditioning of",
                    "I suspect the solver stalled due to high condition number in",
                    "Measure how scaling the rows reduces the condition number of",
                ],
                [
                    "the Jacobian matrix `$J(x)$` near the singular point.",
                    "the dense Vandermonde matrix in `fit_polynomial()`.",
                    "the finite difference operator on the stretched mesh.",
                    "the normal equations `$A^T A$` compared with QR factorization.",
                    "the stiff Hessian block during Newton convergence.",
                ],
            ),
            (
                [
                    "Check the residual norm and gradient magnitude after each step of",
                    "Verify numerical stability and second-order convergence for",
                    "The finite difference approximation loses accuracy if the step size in",
                    "Compare the analytic gradient against the finite difference check in",
                ],
                [
                    "the conjugate gradient solver in `src/solver/cg.py`.",
                    "the implicit Euler integrator when the eigenvalue spectrum is stiff.",
                    "`compute_residual()` drops below machine epsilon `$10^{-16}$`.",
                    "the preconditioned GMRES loop before raising the iteration cap.",
                    "the matrix norm estimator across both ill-conditioned cases.",
                ],
            ),
        ],
    ),
    (
        "physics/3d",
        [
            (
                [
                    "Let us check why fast cloth vertices exhibit tunneling through",
                    "Increasing the substep count should prevent tunneling against",
                    "We need continuous collision checks to stop tunneling across",
                    "Inspect the penetration margin when testing tunneling on",
                    "Verify that zero-motion stamps do not cause tunneling with",
                    "I suspect thin skirt geometry is tunneling right past",
                ],
                [
                    "the static collider mesh during sudden leg motion.",
                    "the capsule static colliders attached to `hips_bone`.",
                    "the floor static collider when gravity accelerates the hem.",
                    "the thigh static collider inside `step_cloth_sim()`.",
                    "the thin proxy collider under low substep budgets.",
                ],
            ),
            (
                [
                    "Check how zero-motion stamps initialize velocity during",
                    "Make sure the pose transition blends cleanly without snapping on",
                    "Let us inspect the quaternion interpolation across the pose transition in",
                    "Verify that bone skinning and blendshapes stay synchronized during",
                    "When a pose transition starts abruptly, zero-motion stamps prevent",
                    "Inspect why the arm skinning pinched slightly during",
                ],
                [
                    "the idle-to-walk pose transition in `anim_controller.py`.",
                    "the VRM avatar rig exported to `assets/avatar.vrm`.",
                    "the cloth solver warmup frames right after a reset.",
                    "a rapid quaternion rotation near the shoulder joint.",
                    "the facial blendshape track and skirt cloth collision pass.",
                ],
            ),
            (
                [
                    "Check the fragment shader for alpha artifacts around",
                    "Switching to premultiplied alpha should eliminate dark alpha artifacts on",
                    "Verify whether the texture exporter wrote premultiplied alpha for",
                    "Inspect the transparent fringe and alpha artifacts visible in",
                    "Let us confirm that the MToon shader handles premultiplied alpha on",
                    "Check if depth sorting or mipmap bleeding causes alpha artifacts along",
                ],
                [
                    "the hair bangs and eyelash cards in `mtoon.frag`.",
                    "the semi-transparent lace hem rendered in `vrm_preview.exe`.",
                    "the ribbon overlay after linear-to-sRGB conversion.",
                    "the foliage cutout material with `--msaa` enabled.",
                    "the blended eye highlight layers during close-up rendering.",
                ],
            ),
            (
                [
                    "Verify that each physics substep updates static collider transforms before",
                    "Check the quaternion normalization and skinning weights inside",
                    "Inspect whether cloth collision impulses stay bounded during",
                    "Confirm that blendshape normals recompute cleanly inside",
                ],
                [
                    "resolving vertex constraints in `solve_collisions()`.",
                    "the GPU skinning shader for the VRM 1.0 model.",
                    "high-velocity pose transitions with four substeps per frame.",
                    "`update_blendshapes()` without introducing dark shading seams.",
                    "the rigid body contact loop against curved static colliders.",
                ],
            ),
        ],
    ),
    (
        "systems/shell/ime",
        [
            (
                [
                    "Let us check how the Windows IME tracks capital state when",
                    "Verify that capitalization toggles cleanly without breaking pinyin input in",
                    "Inspect why the candidate list stayed hidden after changing capital state in",
                    "Check the composition string and candidate list positioning when",
                    "Confirm that pinyin conversion resets its composition string cleanly after",
                    "Make sure capitalization and Shift-key state stay synchronized in",
                ],
                [
                    "the TSF text service inside `src/ime/tsf_service.cpp`.",
                    "the English-Chinese toggle while typing mixed camelCase code.",
                    "the floating candidate list window on high-DPI monitors.",
                    "`OnCompositionTerminated()` receives an external focus switch.",
                    "a fast backspace clears the remaining pinyin buffer.",
                ],
            ),
            (
                [
                    "Verify that the Windows Job Object assigns both the redirector and",
                    "Because the venv launcher spawns a redirector process, our Job Object must",
                    "Check that `CreateFileW` opens the log with shared read access so",
                    "Confirm the peak working set stays below 175 MiB when",
                    "Monitor both current working set and lifetime peak working set while",
                    "Ensure the CPU worker exits cleanly on idle without leaving",
                ],
                [
                    "the actual Python interpreter PID before loading the model.",
                    "contain the entire process tree under `KILL_ON_JOB_CLOSE`.",
                    "the host can append, truncate, or rename `transcript.jsonl` freely.",
                    "`worker.py` decodes long segments on four CPU threads.",
                    "orphan redirector processes after the MCP server closes stdio.",
                ],
            ),
            (
                [
                    "Check why PowerShell rejected the script redirect when running",
                    "Use binary UTF-8 stdio pipes in the thin server so",
                    "Verify that shared read handles close immediately after each poll in",
                    "Inspect whether Windows working set trimming affects latency during",
                ],
                [
                    "`npm.cmd` instead of the blocked `npm.ps1` wrapper.",
                    "Chinese characters never hit the legacy Windows codepage.",
                    "`src/cot_translator/transcript.py` without holding file locks.",
                    "repeated warm translations on the 16 GB laptop.",
                    "the startup `hello` and `load` containment handshake.",
                ],
            ),
        ],
    ),
    (
        "swe/debug",
        [
            (
                [
                    "Let us run a quick smoke test before merging",
                    "Add an automated regression test covering the edge case in",
                    "Check the git diff carefully inside the isolated worktree before",
                    "Verify that the resumable checkpoint recovers cleanly after",
                    "Confirm the debounce timer prevents flickering switches during",
                    "Ensure the deployment script stays idempotent even when",
                ],
                [
                    "the live MCP plugin bundle at `~/.gemini/config/plugins/cot-translator`.",
                    "`src/cot_translator/mcp_server.py` so the preemption bug cannot return.",
                    "cleaning up the detached worktree and committing to `main`.",
                    "an interrupted final line write in `checkpoint.jsonl`.",
                    "rapid background subagent updates across multiple conversations.",
                ],
            ),
            (
                [
                    "Inspect the JSON-RPC payload size so every poll response stays",
                    "Check why the sandbox blocked network access while running",
                    "Verify that the build artifact contains no external URLs before",
                    "Trace the entire pipeline from transcript truncation detection to",
                    "Confirm the opaque poll cursor advances on both new records and",
                    "Verify that failed placeholder checks trigger a safe fallback without",
                ],
                [
                    "well under the 256 KiB wire budget and 1 MiB trajectory cap.",
                    "`npm.cmd install` inside the workspace-write Codex container.",
                    "packaging `dist/panel.html` into the plugin directory.",
                    "sparse-index lookup inside `transcript_full.jsonl`.",
                    "asynchronous worker translation completions for older pages.",
                ],
            ),
            (
                [
                    "Review the exact patch lines and audit report before uploading",
                    "Check whether truncation markers in compact logs trigger",
                    "Verify that the privacy audit rejects any leaked token in",
                    "Let us compare the diff summary and smoke test output after",
                    "Ensure the regression suite validates both beam fallback and",
                    "Confirm the cache key invalidates automatically when swapping",
                ],
                [
                    "the exported training splits to the remote GPU runtime.",
                    "the `pending_full` retry path without caching partial text.",
                    "`export/sanitization_audit.json` prior to publication.",
                    "rebuilding the single-file UI with `--skip-build` disabled.",
                    "idempotent settings updates under optimistic revision conflicts.",
                ],
            ),
            (
                [
                    "Run the full pytest regression suite and verify the smoke test on",
                    "Inspect the cursor pagination anchor so out-of-window completions never corrupt",
                    "Double-check the audit summary, payload schema, and sandbox limits in",
                    "Make sure the fallback path preserves every protected code span during",
                ],
                [
                    "the live installed plugin before tagging the GitHub release.",
                    "`before` pagination in `ui/src/state.ts`.",
                    "the six-tool MCP contract for the sidebar application.",
                    "unclosed streaming Markdown fences and inline LaTeX formulas.",
                ],
            ),
        ],
    ),
]


def _build_entries() -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for domain, groups in _DOMAIN_SPECS:
        for prefixes, suffixes in groups:
            for prefix in prefixes:
                for suffix in suffixes:
                    sentence = f"{prefix} {suffix}"
                    key = sentence.casefold()
                    if key not in seen:
                        seen.add(key)
                        entries.append((sentence, domain))
    return entries


_ENTRIES = _build_entries()
SYNTHETIC_DOMAINS: dict[str, str] = {text: domain for text, domain in _ENTRIES}


def synthetic_term_sentences() -> list[str]:
    """Return curated long-tail technical thinking sentences for Stage 2 full training."""
    return [text for text, _ in _ENTRIES]
