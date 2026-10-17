# Known limitations and roadmap (Foundry AI 3.0)

## Google Cloud
- **No live Gemini or Imagen measurements.** Every GCP project available to the development account has billing
  disabled (re-verified 2026-10-17: HTTP 403). The ADK agents, Gemini column mapping, Gemini sample screening
  and the Imagen inpainting adapter are tested only with scripted / fake clients.
- When Gemini is unavailable, every result is labelled with `local_rules` provenance and a fallback reason.
- Not deployed to Cloud Run. Deployment creates billable resources and needs explicit approval.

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
- Scanned PDFs (no OCR) are not supported. Free-text PDFs need Gemini.
- Header terminology rules cover English AIAG-4 / AIAG-VDA vocabulary. Other languages and templates go through
  structural header detection, then Gemini or engineer mapping, and are remembered per project.
- The local relation adapter is a generic thesaurus. On the held-out audit set it reaches 57 % four-class
  accuracy.
- Action Priority (AIAG-VDA AP tables) is not implemented as a risk method.

## Platform
- Metadata uses SQLite on the instance (`--max-instances 1` on Cloud Run). Durable multi-instance operation needs
  Firestore or Cloud SQL behind the `Database` interface.
- Background jobs run in-process. On Cloud Run they need `--no-cpu-throttling`, which is set in the deploy script,
  and are lost on instance restart: restarted jobs are marked failed. Cloud Tasks / Cloud Run Jobs are the next
  step.
- `X-User` is a display name, not authentication. Production identity should come from IAP / IAM.
- ADK Workflows 3 to 6 (defect spec, plausibility review, performance interpretation, corrective action) are
  planned; those steps currently use direct Gemini calls or deterministic templates.

## Roadmap
1. Enable billing and measure: Gemini agents (`POST /api/agents/evaluate`), Gemini vs local audit, Imagen vs
   procedural defects on the same benchmark.
2. ADK Workflows 3 to 6, then remove the remaining direct `llm.generate` call sites (except the LLM-only baseline).
3. Firestore persistence, Cloud Tasks / Cloud Run Jobs for training, Cloud Run deployment.
4. A second benchmark category (for example transistor or bottle) to test whether the results generalise.
5. Reference labels and regions reviewed by a qualified quality engineer.
