# Two-minute portfolio demo

| Time | Show | Say |
|---|---|---|
| 0:00–0:20 | Open the overview. Point to the coverage and availability cards. | Pulse checks approved HTTP endpoints and shows how much of each reporting window it actually observed. This public walkthrough uses a synthetic replay. |
| 0:20–0:45 | Open Gateway API, then scroll to its check evidence. | Here is the difference between a failed HTTP response and a missing observation. The chart leaves a gap when there is no evidence. |
| 0:45–1:15 | Open Incidents and the Gateway timeline. | Two consecutive failures opened this incident. A successful check started recovery. The next successful check resolved it. |
| 1:15–1:40 | Open the public status page. | The status page shows the approved service labels, their last observation, and public incident history. |
| 1:40–2:00 | Open the architecture diagram or explain it from the README. | PostgreSQL stores due slots and leases. A worker claims a slot, makes the HTTP request outside the transaction, and only commits if its lease is still current. |

For a live interview, start Compose and seed the demo before the call. Allow several minutes for the controlled cycle to run. Use the latency, coverage, and incident values actually visible on screen. The deployment supports read-only public demonstration and runs authenticated workspace features locally.
