# Phase 7: Face Detection and Recognition

Phase 7 adds recognition as an independent, replaceable service after person detection and tracking. It does not mark attendance and does not depend on attendance rules.

## Pipeline

`frame -> person track -> face detector -> quality gate -> alignment -> embedding -> class roster matcher -> temporal confirmation`

The service is keyed by `track_id`, so multiple students can be recognized in one frame without confusing track identity with student identity.

## Model boundaries

- `FaceDetector` is the detection interface; `OpenCVFaceDetector` is the portable baseline adapter.
- `FaceEmbeddingModel` is the embedding interface.
- `InsightFaceEmbeddingModel` is an optional production adapter with CUDA/CPU provider selection.
- Core recognition uses only NumPy vectors and does not depend on a specific inference framework.

A production deployment can replace either adapter without changing roster matching, quality rules, caching, or temporal confirmation.

## Quality gates

Configurable checks reject weak input before matching:

- blur via Laplacian variance
- insufficient native face size
- lighting outside the configured range
- extreme angle when landmarks are available
- occlusion score when supplied by a detector adapter

Rejected faces return `quality_rejected` and cannot become confirmed identities.

## Roster-scoped matching

`RosterEmbedding` inputs are supplied for the relevant class only. Cosine similarity is calculated against that roster, not the entire school. A score below `similarity_threshold` becomes unknown.

## Temporal confirmation and caching

A track first produces `candidate`. The same identity must be observed for the configured `confirmation_frames` within the cache window before returning `confirmed` with a student ID. A single weak result never confirms identity.

Recognition is skipped while the per-track cache is within `recognition_interval_seconds`. Cache and evidence entries expire after `cache_ttl_seconds`. This reduces unnecessary embedding work while keeping track association current.

## Secure embeddings

`EmbeddingCipher` encrypts vectors with Fernet before persistence. The key must be supplied through `FACE_EMBEDDING_KEY`; no key is hard-coded. Ordinary APIs must not return embedding material. `StudentFaceEmbedding` remains a protected persistence model and should be managed only by an enrollment service with strict authorization.

## Configuration

- similarity threshold
- confirmation frame count
- recognition interval
- cache expiration
- embedding model name
- minimum face size
- blur threshold
- lighting thresholds
- maximum face angle
- maximum occlusion score

Face recognition does not create attendance records. Phase 8 attendance consumes only stable recognized identities through its own multi-frame business rules.
