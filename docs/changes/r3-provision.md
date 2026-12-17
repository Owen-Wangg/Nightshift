### Changed (faster ns upgrade, onboard, build-image and doctor)
- Waiting for a stack or an image build checks at once and then every 2 s (5 s after 30 s, 10 s after a minute), instead of sleeping 10 s first. A finished stack or build is noticed about 5 s sooner on average.
- `ns upgrade` now waits up to 60 s for the runtime to be READY on the new image before it prints "Done", and says what to check if it is not yet. Before, "Done" could appear while the runtime still served the old image.
- `ns doctor` runs its runtime, stack, image, upload and read checks together and prints them in the usual order. The ECR image lookup is done once per image.
- Image builds run on `BUILD_GENERAL1_LARGE` (more CPU, faster cold builds). The build message now says 4 to 5 minutes. Run `ns admin deploy-base` to apply the larger build project.
