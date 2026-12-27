# Before this goes public

The repository is complete, but it stays private until every box is ticked.

- [ ] **Written permission** from Paavni Organic Farms to publish. The overview this work is
      based on is marked confidential, so permission to build is not permission to publish.
      Ask about each of these separately:
  - [ ] naming Paavni and MilkMaster
  - [ ] publishing the gate design, the charging rules and the penalty tiers
  - [ ] showing the screenshots and the video
- [ ] If the names are not approved, remove them. `git grep -niE "paavni|milkmaster"` lists
      every place. The app itself uses neutral names (Plant, East Hub, West Hub). They also
      stay in the Git history, so publish a fresh repository with one new commit.
- [ ] **Agree a licence** with the owner, add it as `LICENSE`, and update `NOTICE.md`.
- [ ] Check that no real data, document or password has been added:
      `git log --all --stat` and a secret scan.
- [ ] CI is green on `main`.
- [ ] Then: **Settings → General → Danger Zone → Change visibility**.
- [ ] After publishing, open the README while signed out and check that the video plays. If it does
      not, edit the README on GitHub, drop `docs/video/day-close-demo.mp4` in again, and replace the
      old link.
