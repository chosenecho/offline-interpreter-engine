# Contributing

Start with the [engine design](DESIGN.md). Update the contract, tests and [unreleased notes](CHANGELOG.md) together when behavior changes.

Open a small change with a description of the failure, the affected platform and the expected behavior. Keep UI, permissions, network access and persistence in the host. Preserve both external PCM and managed audio when changing session behavior.

Run the [host tests](README.md#build-a-replay-client). For binding changes, build the corresponding [packaged example](docs/mobile.md). Include toolchain, ABI, model manifest version, commands, and whether results came from hardware, an emulator or a host. Keep missing checks explicit. Use generated inputs for public reproductions and report aggregate results.

Do not commit models, voiceprints, recordings, transcripts, device identifiers, personal paths, signing data or local caches. Document the provenance and terms of new dependencies in [the inventory](THIRD_PARTY_NOTICES.md). Contributions of original code use the repository's [MIT license](LICENSE).
