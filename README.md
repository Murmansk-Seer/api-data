# SeerAPI optional portrait discovery

This branch hosts a static API for the Murmansk-Seer fork's optional portrait
corrections. It is not the upstream SeerAPI service and does not host the
database or the PNGs.

The bytes served from `v1/data/portrait-corrections-index.json` are copied from
the verified `seerapi-data-v5` Release asset of the same name. Check the
published database, manifest and image digests before republishing the index.
Never advance this endpoint with an unverified release index.
