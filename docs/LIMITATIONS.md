# Known limitations and roadmap

## Current limitations

**AI / evaluation**
- **Gemini has not yet been exercised against live Vertex AI from this environment.** The configured project
  returns `403 billing not enabled`. The Gemini code paths are covered by tests using a scripted client
  (schema validation, citation checks, hallucinated IDs, fallback), but there are no live Gemini metrics yet.
- The evaluation sets are small (9 + 9 + 14 failure modes), synthetic, and labelled by the developers. They are
  useful for regression and comparison, not as evidence of field performance.
- The local rules adapter (used without Gemini) is a generic thesaurus matcher. On the held-out set it reaches
  57 % four-class accuracy with 2 false negatives (measured).
- Vagueness detection uses configurable phrase lists. For example, "Per drawing" is *not* treated as vague, and
  the held-out label for E-04 disagrees with that rule.
- Action Priority (AIAG-VDA AP tables) is not implemented. Risk ranking supports RPN, severity, and S×O
  thresholds.

**Extraction**
- Scanned (image-only) PDFs are not supported (no OCR). Free-text PDFs require Gemini.
- Multi-row or nested headers, and tables without ruling lines, may not be detected deterministically.
- `.xls` (legacy Excel) and CSV are not accepted.

**Platform**
- Metadata is stored in SQLite on the instance. On Cloud Run this is ephemeral, which is why the deploy script
  pins `--max-instances 1`. Durable multi-instance operation needs Firestore or Cloud SQL behind the existing
  `Database` interface.
- `X-User` is a display name for audit attribution, not authentication. Production identity should come from
  IAP or IAM headers.
- Uploads are processed synchronously in the request (fine for documents of the size used here). Large
  documents need a background job queue (Cloud Tasks).
- The Docker image has not been built in this environment because Docker isn't installed. The production
  configuration was verified by running the app with the container's environment layout.
- The 3D asset is procedurally generated, simple geometry. Mapping is per component ID, not per feature.

## Roadmap

1. Run the evaluation with Gemini on Vertex AI and publish the hybrid vs LLM-only vs keyword comparison.
2. Get the reference labels reviewed by a qualified quality engineer, and enlarge the held-out set.
3. Firestore persistence and Cloud Tasks for asynchronous extraction; BigQuery export of findings for
   cross-line analytics.
4. AIAG-VDA Action Priority tables as a configurable risk method.
5. OCR for scanned documents (Document AI) and support for nested headers.
6. IAP-based identity and role-based approval (only authorised roles can approve corrective actions).
7. Feature-level 3D mapping (e.g. an individual bolt) and CAD (STEP) conversion to GLB.
8. Change-impact analysis: when an FMEA revision changes severity, re-check the affected controls automatically.
