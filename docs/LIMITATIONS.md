# Known limitations and roadmap (Foundry AI 3.0)

## Google Cloud
- Live on project `project-09206694-a5aa-4aef-a6a`: Gemini 2.5 Flash on Vertex AI (ADK agents), Gemini Image
  (`gemini-3.1-flash-image`), Cloud Storage, Firestore, Cloud Run, Cloud Build, Artifact Registry.
- Agent quality is measured only for W1 (document → findings) against reference labels. W3 to W6 ran live in the
  cloud end-to-end check, but their output quality has no reference set yet.
- Gemini Image has been verified on a handful of images only. The 3-seed benchmark with it has not been run, so
  the measured results below still come from the local procedural generator.
- When Gemini is unavailable, every result is labelled with `local_rules` provenance and a fallback reason.

## Visual inspection
- Synthetic defects in the measured benchmark come from the local procedural generator, a simplified model of
  real defects. Results with Imagen may differ.
- **FMEA-guided synthetic data did not beat the normal-only PatchCore detector overall** on MVTec capsule. It
  did beat random synthetic generation. See the README for the per-seed analysis.
- The "adapted PatchCore" variant was introduced after a smoke run on the same test set. Both variants are
  reported, but the fused results are not a pre-registered test.
- Small real test sets (about 20 defects per category) give wide confidence intervals.
- Benchmark regions and the label → failure-mode mapping were configured by the developers, not by a qualified
  quality engineer.
- The door-handle sample has no real defect images, so its real-defect validation is **incomplete**.
- Models are experimental and CPU-trained (frozen ResNet-18 features). They are not qualified for production
  inspection. Inference outcomes are triage suggestions; a confirmed defect creates only a *draft* NCR.
- Two benchmark runs crashed with a native segfault (exit 139) while other PyTorch processes ran concurrently.
  The runner now checkpoints each seed. Run benchmarks without concurrent heavy jobs.

## Documents and audit
- Large documents work but take time. On Cloud Run, a 1,000-failure-mode PFMEA takes about 27 minutes of agent
  analysis. Gemini quota is the limit: rate-limited batches are retried in the bounded review rounds, and failure
  modes still unjudged after round 3 are judged by the rules adapter, labelled as such. Parallelism is set by
  `FOUNDRY_AGENT_PARALLELISM` (default 16).
- Identifier cells wrapped by narrow PDF columns are rejoined by a conservative rule (a code fragment followed by
  a digits/capitals line). A wrap that matches the rule but is not an identifier would be joined wrongly.
- Scanned PDFs (no OCR) are not supported. Free-text PDFs need Gemini.
- Header terminology rules cover English AIAG-4 / AIAG-VDA vocabulary. Other languages and templates go through
  structural header detection, then Gemini or engineer mapping, and are remembered per project.
- The local relation adapter is a generic thesaurus. On the held-out audit set it reaches 57 % four-class
  accuracy.
- Action Priority (AIAG-VDA AP tables) is not implemented as a risk method.

## Platform
- Cloud Run runs a single instance (`--max-instances 1`). State is in Firestore and Cloud Storage, but background
  jobs run in-process (`--no-cpu-throttling`): a restart marks running jobs failed instead of resuming them.
  Cloud Run Jobs / Cloud Tasks are the next step.
- There is no in-app sign-in. `X-User` is a display name for audit history, not authentication.
- **Public demo mode** (`FOUNDRY_PUBLIC_MODE`, `deploy/cloudrun.sh PUBLIC=1`) bounds what anonymous visitors can
  cost or break; it does not authenticate them. Limits: write requests per visitor per minute, AI / training
  requests per visitor per hour, an all-visitor daily cap on AI / training requests and on paid image generation
  (persisted in the database), at most 8 paid images per batch, bulk evaluation endpoints and deletion of sample
  and benchmark projects only with the admin key. Visitors can still edit records and review decisions in shared
  projects; samples can be reloaded from the registry. Per-visitor limits are kept in memory and reset when the
  instance restarts; the daily caps do not.

## Roadmap
1. Gemini Image vs procedural defects on the same 3-seed benchmark.
2. Reference sets for W3 to W6 output quality; improve W1 control-link precision on the door-handle sample.
3. Cloud Run Jobs for training and generation, so jobs survive restarts and the service can scale out.
4. A second benchmark category (for example transistor or bottle) to test whether the results generalise.
5. Reference labels and regions reviewed by a qualified quality engineer.
6. In-app sign-in (IAP or Identity Platform) for multi-user projects.
