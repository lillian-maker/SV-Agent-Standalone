# ADR 0008: TokenHub video generation runtime

- Status: accepted
- Date: 2026-11-06
- Owners: product, architecture, security
- Related: [S1-S6 video pipeline design](../product/s1-s6-video-pipeline-design.md), [model routing plan](../product/model-routing-plan.md)

## Context

SV-Agent previously stopped at scripts, Storyboards and a static animatic preview. It had no video
provider, no media intake, no ffprobe probe and no video artifact ledger. The research proposal
(`docs/research/sv-agent-video-model-selection.md`) listed the provider and safety gates but did not
authorize implementation.

The user approved the S1-S6 direction, topped up all selected models and asked to continue the video
generation chain. The first implementation uses Tencent TokenHub only. `vod` has no video endpoint.

## Decision

1. Video generation is an asynchronous provider task, not a synchronous HTTP call.
2. `VideoProvider` is a separate port from `ScriptProvider`. It has `submit` and `get_status`, stable
   `VIDEO_*` error codes and an explicit provider/model/task identity.
3. The default video models are:
   - S1 `minimax-video-h3`, fallback `kling-video-v4`
   - S2 `kling-video-v3`, fallback `kling-video-v4`
   - S3 `kling-video-motion-control-v3.0`, fallback `pixverse-video-c1`
   - S4 `kling-video-v4`, fallback `kling-video-v3`
   - S5 `kling-video-v3`, fallback `kling-video-v4`
   - Fast `pixverse-video-c1`, fallback `minimax-video-h3`
4. Provider credentials resolve through the existing encrypted `provider_credentials` service. The
   video runtime reads the `tokenhub` credential only.
5. PostgreSQL is the fact source. `video_generations` is the mutable current head.
   `video_generation_events` is append-only and records queued, submit_attempted, submitted, running,
   succeeded and failed facts. The provider task id is a private runtime field and is not returned by
   the public API.
6. Media is downloaded immediately to a controlled local root (`outputs/video-generations` by
   default), hashed with SHA-256, probed with ffprobe, and stored by relative path. Signed provider
   URLs are never persisted.
7. Before a paid submit, the runtime commits a `submit_attempted` event. If a retry sees that event
   without a provider task id, it fails closed with `VIDEO_SUBMIT_UNRECONCILED` instead of risking a
   second charge.
8. The first implementation supports text-to-video only. Image-conditioned generation, Kling motion
   control, image generation, TTS and music are separate follow-ups. The S3 route is registered but
   its motion-control request is not yet executable.
   - Implementation status (2026-11-12): the motion-control request is now executable
     (`apps/api/app/adapters/providers/tokenhub_video.py`), and a real S3 run completed in
     production on 2026-11-09 (`docs/architecture/system-overview.md` §127). Image generation and
     TTS ship through separate provider adapters; music remains out of scope.
9. The application remains unauthenticated. Publishing, rights approval, commercial approval and
   production acceptance are still out of scope.

## Consequences

- The API image and worker image must include `ffmpeg` / `ffprobe`.
- A failing provider is recorded as a failed generation. Infrastructure failures propagate to Celery
  retry. A provider task that may have been submitted is never blindly resubmitted.
- The video output directory must be on durable storage in deployment; the local default is only for
  local and single-node use.
- Motion control is a specialized capability. The PixVerse C1 fallback is a degraded path and must be
  labeled as such, not presented as motion transfer.
- The first paid smoke results are recorded in the model routing plan. A provider 200 is not content,
  rights or publication approval.
