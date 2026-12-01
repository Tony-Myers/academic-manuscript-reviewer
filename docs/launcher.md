# Optional macOS launcher

The existing service-script workflow remains supported. The candidate also includes the frozen native control-window source and local controller. This is optional source, not a signed/notarised downloadable app.

Build on macOS with the Xcode command-line tools using `bash scripts/build_native_launcher.sh`. The builder writes a local candidate under the ignored `local_results/launcher-candidate/native/` folder and binds the bundle to this checkout. Do not distribute a locally built bundle without inspecting its embedded checkout path. `scripts/build_reviewer_control.sh` retains the AppleScript control-window fallback.

The controller checks process ownership, model readiness and shared model-use permission; an isolated profile cannot switch/unload the normal model server. Local controller records and logs belong in private runtime folders. This source was regression-tested with mock controller replies, not with new model inference or a fresh native-app signing/build validation.

`./scripts/reviewer.sh` supports explicit normal/development stores, connects to an already running model server and refuses an unspecified store. It is separate from `qwen_service.sh`, which can manage the model server. Read the script usage before using these advanced instance controls.
