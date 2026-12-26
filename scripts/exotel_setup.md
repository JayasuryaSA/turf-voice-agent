# Day 18: phone calls into the voice agent

How a call travels:

```
phone -> Exotel number 04447612643 -> Exotel hands the call to LiveKit's SIP address
      -> LiveKit makes a room (call-<number>-…) and asks for agent "turf-echo"
      -> your worker (already connected out to LiveKit) answers -> your API on localhost
```

Exotel never contacts your computer. Only the Razorpay payment webhook needs a tunnel.

> **Confirmed from docs:** LiveKit's side (trunk, login, dispatch rule naming the agent).
> **Not confirmed:** the exact Exotel screens and whether the free trial allows this. Those
> steps are marked **(check)**. Do the softphone test first; it does not depend on Exotel.

## 1. Create the LiveKit trunk and rule

1. In `.env` choose a login (any values; keep the password long):
   `LIVEKIT_SIP_USERNAME=turf` and `LIVEKIT_SIP_PASSWORD=<something long>`.
   Run the command below with them blank to get a suggested password.
2. Run it (safe to repeat; it never makes duplicates):

   ```powershell
   uv run python -m app.telephony.livekit_sip
   ```

3. LiveKit console -> **Telephony -> Configuration**: copy the **SIP URL** (looks like
   `xxxxxxx.sip.livekit.cloud`). If this page shows no SIP URL, SIP is not on for your plan.
4. Wait a few seconds; LiveKit spreads changes to all regions.
5. Start the API and the worker (`uv run python -m app.voice.worker dev`). The worker must be
   running or callers hear silence.

## 2. Free test with a softphone (do this before Exotel)

LiveKit does not accept "registration", so do not register an account. Make a **direct call** to
a SIP address from a SIP app (Linphone, Zoiper, MicroSIP):

- Address to call: `sip:anything@<SIP URL from step 1.3>`
- When asked for a login, use `LIVEKIT_SIP_USERNAME` and `LIVEKIT_SIP_PASSWORD`.
- Some apps insist on an account first; if so, make a dummy one and still dial the full address.
- To test "don't ask for my number", set the app's own username to a 10-digit number, e.g.
  `6381695683`. The worker log should then show `voice.caller.id ... known=True`.

Expected: the agent greets you, you book a slot, the payment link arrives on WhatsApp/Telegram.

## 3. Connect Exotel (check)

Goal: calls to `04447612643` are sent to `sip:<SIP URL>` with the login from step 1.

**Route A: App Bazaar (check).** my.exotel.com -> App Bazaar -> create an app -> add a
**Connect** applet -> in **Dial Whom** enter a SIP address (`sip:<SIP URL>`) -> publish -> attach
the app to the number. Where Exotel takes the SIP username and password is **not confirmed**;
force G.711 µ-law if there is a codec setting.

**Route B: ask Exotel (check).** Exotel's LiveKit guide says to email hello@exotel.com and their
team sets up the mapping. Send:

> Subject: Route inbound calls on 04447612643 to LiveKit SIP
>
> Hi, please route inbound calls on my trial number 04447612643 to our LiveKit SIP address
> `sip:<SIP URL>` (SIP digest login to follow securely). Is SIP routing available on a trial
> account, and does it pass the caller's real number (From / caller ID) to the destination?

Never paste the password into an email; Exotel will say how to share it.

## 4. Check the first real call

Worker log lines to look for:

- `voice.caller.id ... known=True` means the caller's number arrived and will not be asked.
  `known=False` means Exotel sent no usable number (or sent its own); the agent asks as before.

| Symptom | Check |
|---|---|
| Call connects, nobody speaks | Worker running? Rule names agent `turf-echo`? Waited a few seconds? |
| 403 Forbidden | Login in the app does not match `LIVEKIT_SIP_USERNAME` / `PASSWORD` |
| 503 from LiveKit | Wrong SIP address, or Exotel's known 503 report: ask Exotel support |
| Garbled or one-way audio | Codec: force G.711 µ-law on both sides |

Calls use LiveKit's free 1,000 outside-SIP minutes (hard cap) and your Gemini quota.
