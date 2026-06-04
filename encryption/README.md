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

The codec supports multiple keys to model key rotation. [codec.py](codec.py) holds a registry of keys (`default_keys`,
keyed by key ID) and a single *active* key ID (`default_active_key_id`) used to encrypt new payloads. On decode, the
codec looks up the key by the `encryption-key-id` recorded in each payload's metadata, so it can decrypt anything
encrypted with *any* key still in the registry — even keys that are no longer active.

This is what makes rotation safe: add the new key to the registry, switch the active key to it, and older workflows
encrypted with the previous key still decode.

The active key ID can be overridden at runtime with the `ENCRYPTION_ACTIVE_KEY_ID` environment variable, so you can test
rotation without editing code. For example:

1. Start the worker and run a workflow with the default active key (`test-key-id-1`):

       uv run encryption/worker.py
       uv run encryption/starter.py

   The payloads are encrypted with `test-key-id-1`.

2. Stop the worker and restart it (plus the codec server) with the active key rotated to `test-key-id-2`:

       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-2 uv run encryption/worker.py
       ENCRYPTION_ACTIVE_KEY_ID=test-key-id-2 uv run encryption/codec_server.py

3. Run another workflow — its payloads are now encrypted with `test-key-id-2`, while the workflow from step 1 (encrypted
   with `test-key-id-1`) still decodes correctly because both keys remain in the registry.

If you decode a payload whose key ID is *not* in the registry (e.g. you remove a key that's still in use), the codec
raises an `Unrecognized key ID` error — demonstrating why old keys must be retired only after no workflows depend on
them.

Same case with the web UI. If you go to the web UI, you'll only see encrypted input/results. But, assuming your web UI
is at `http://localhost:8233` (this is the default for the local dev server), if you set the "Remote Codec Endpoint" in the web UI to `http://localhost:8081` you can
then see the unencrypted results. This is possible because CORS settings in the codec server allow the browser to access
the codec server directly over localhost. They can be changed to suit Temporal cloud web UI instead if necessary.