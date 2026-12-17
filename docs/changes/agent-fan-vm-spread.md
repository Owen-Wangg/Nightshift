### Changed (ns fan)
- `ns fan --new-session` gives every group of at most 3 jobs its own microVM: when fewer idle pool sessions exist than needed, new session ids are used for the missing groups instead of sharing one microVM.
- All groups start in parallel threads (cold starts overlap) instead of one after another. Local state saves are serialised, so records from every group are kept.
- The "N jobs will share one microVM" notice is replaced by a line saying how many microVMs start cold. Works with older runtime images (no runtime change).
