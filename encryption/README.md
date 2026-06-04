# Encryption Sample

This sample shows how to make an encryption codec for end-to-end encryption. It is built to work with the encryption
samples [in TypeScript](https://github.com/temporalio/samples-typescript/tree/main/encryption) and
[in Go](https://github.com/temporalio/samples-go/tree/main/encryption).


For this sample, the optional `encryption` dependency group must be included. To include, run:

    uv sync --group encryption

To run, first see [README.md](../README.md) for prerequisites. Then, run the following from the root directory to start the
worker:

    uv run encryption/worker.py

This will start the worker. Then, in another terminal, run the following to execute the workflow:

    uv run encryption/starter.py

The workflow should complete with the hello result. To view the workflow, use [temporal](https://docs.temporal.io/cli):

    temporal workflow show --workflow-id encryption-workflow-id

Note how the result looks like (with wrapping removed):

```
    Output:[encoding binary/encrypted: payload encoding is not supported]
```

This is because the data is encrypted and not visible. To make data visible to external Temporal tools like `temporal` and
the UI, start a codec server in another terminal:

    uv run encryption/codec_server.py

Now with that running, run `temporal` again with the codec endpoint:

    temporal workflow show --workflow-id encryption-workflow-id --codec-endpoint http://localhost:8081

Notice now the output has the unencrypted values:

```
    Result:["Hello, Temporal"]
```

This decryption did not leave the local machine here.

## Key rotation

The codec supports multiple keys to model key rotation. [codec.py](codec.py) holds a registry of all known keys
(`all_keys`, keyed by key ID) and a single *active* key ID (`default_active_key_id`) used to encrypt new payloads. On
decode, the codec looks up the key by the `encryption-key-id` recorded in each payload's metadata, so it can decrypt
anything encrypted with *any* key in the loaded registry — even keys that are no longer active.

This is what makes rotation safe: add the new key to the registry, switch the active key to it, and older workflows
encrypted with the previous key still decode.

Two environment variables let you test rotation/retirement scenarios without editing code:

- `ENCRYPTION_ACTIVE_KEY_ID` — which key new payloads are encrypted with (default `test-key-id-1`).
- `ENCRYPTION_KEY_IDS` — a comma-separated subset of `all_keys` to actually load. Use this to *simulate retiring* a key
  (e.g. `ENCRYPTION_KEY_IDS=test-key-id-2` drops `test-key-id-1` from the registry so payloads encrypted with it can no
  longer be decoded). When unset, all keys load.

For example:

1. Start the worker and run a workflow with the default active key (`test-key-id-1`):

       uv run encryption/worker.py
       uv run encryption/starter.py

   The payloads are encrypted with `test-key-id-1`.

2. Stop the worker and restart it (plus the codec server) with the active key rotated to `test-key-id-2`:

       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-2 uv run encryption/worker.py
       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-2 uv run encryption/codec_server.py

3. Run another workflow — its payloads are now encrypted with `test-key-id-2`, while the workflow from step 1 (encrypted
   with `test-key-id-1`) still decodes correctly because both keys remain in the registry.

If you decode a payload whose key ID is *not* in the loaded registry (e.g. you retire a key that's still in use), the
codec raises an `Unrecognized key ID` error — demonstrating why old keys must be retired only after no workflows depend
on them.

### Retiring a key used by Schedules

A live workflow execution is short-lived, but a Schedule stores its workflow **input as a payload that is encrypted
once, at create/update time**, and reuses it on every fire. That stored input stays encrypted with whatever key was
active when it was set — so before you can safely *retire* a key, you must re-encrypt any schedule inputs that still
depend on it. [schedule.py](schedule.py) demonstrates this.

It takes a `--schedule-id` (default `encryption-schedule-id`) so you can run multiple schedules, plus a `list` action
that describes every schedule and shows which key its input depends on and whether it can still be decoded:

    uv run encryption/schedule.py {create|reencrypt|describe|delete} --schedule-id <id>
    uv run encryption/schedule.py list

To walk through a partial-rotation scenario:

1. With `test-key-id-1` active, create two schedules that fire every minute with encrypted input, and run the worker so
   they actually fire:

       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-1 uv run encryption/schedule.py create --schedule-id sched-a --name Alice
       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-1 uv run encryption/schedule.py create --schedule-id sched-b --name Bob
       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-1 uv run encryption/worker.py

2. Rotate the active key to `test-key-id-2` and re-encrypt **only** `sched-a`, leaving `sched-b` on the old key:

       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-2 uv run encryption/schedule.py reencrypt --schedule-id sched-a

   `list` shows the split — both still decode because both keys are loaded:

       uv run encryption/schedule.py list
       # sched-a: key(s)=['test-key-id-2'] -> OK, decoded=['Alice']
       # sched-b: key(s)=['test-key-id-1'] -> OK, decoded=['Bob']

3. Now retire `test-key-id-1` by loading only `test-key-id-2`. The reencrypted schedule is fine; the one you forgot is
   not:

       ENCRYPTION_KEY_IDS=test-key-id-2 ENCRYPTION_ACTIVE_KEY_ID=test-key-id-2 uv run encryption/schedule.py list
       # sched-a: key(s)=['test-key-id-2'] -> OK, decoded=['Alice']
       # sched-b: key(s)=['test-key-id-1'] -> CANNOT DECODE (Unrecognized key ID test-key-id-1. ...)

   With the key actually retired, a worker started the same way (`ENCRYPTION_KEY_IDS=test-key-id-2 ...`) can still run
   `sched-a`, but `sched-b`'s next fire fails its workflow task because the input can no longer be decrypted. (Note: if
   any *other* worker is still running with `test-key-id-1` loaded, it will happily decode `sched-b` — every worker that
   polls the task queue must have dropped the key for retirement to take effect.)

4. Once every schedule (and any long-lived or recently-completed workflow you still need to decode) no longer references
   `test-key-id-1`, permanently retire it by removing it from `all_keys` in [codec.py](codec.py).

The important detail is in [schedule.py](schedule.py)'s `reencrypt`: when a schedule is described, its args come back as
*raw, already-encrypted* `Payload` objects. If an update returns those payloads untouched, they are stored verbatim and
stay on the old key. To force re-encryption with the current active key, the sample decodes the raw payloads back into
plain values (the old key must still be loaded for this to succeed) and assigns them as the new args — the client then
re-encodes them with the active key. Note it does not need to know the original input to do this.

To clean up:

    uv run encryption/schedule.py delete --schedule-id sched-a
    uv run encryption/schedule.py delete --schedule-id sched-b

Same case with the web UI. If you go to the web UI, you'll only see encrypted input/results. But, assuming your web UI
is at `http://localhost:8233` (this is the default for the local dev server), if you set the "Remote Codec Endpoint" in the web UI to `http://localhost:8081` you can
then see the unencrypted results. This is possible because CORS settings in the codec server allow the browser to access
the codec server directly over localhost. They can be changed to suit Temporal cloud web UI instead if necessary.