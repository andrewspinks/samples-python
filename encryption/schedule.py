import argparse
import asyncio
import dataclasses
from datetime import timedelta

import temporalio.converter
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleIntervalSpec,
    ScheduleSpec,
    ScheduleState,
    ScheduleUpdate,
    ScheduleUpdateInput,
)
from temporalio.envconfig import ClientConfig

from encryption.codec import EncryptionCodec
from encryption.worker import GreetingWorkflow

DEFAULT_SCHEDULE_ID = "encryption-schedule-id"
TASK_QUEUE = "encryption-task-queue"


def workflow_id_for(schedule_id: str) -> str:
    return f"{schedule_id}-wf"


async def connect() -> Client:
    config = ClientConfig.load_client_connect_config()
    config.setdefault("target_host", "localhost:7233")
    # Use the default converter, but change the codec. The codec's *active* key
    # (see codec.py / ENCRYPTION_ACTIVE_KEY_ID) is what new payloads are
    # encrypted with.
    return await Client.connect(
        **config,
        data_converter=dataclasses.replace(
            temporalio.converter.default(), payload_codec=EncryptionCodec()
        ),
    )


async def create(client: Client, schedule_id: str, name: str) -> None:
    active_key_id = EncryptionCodec().active_key_id
    await client.create_schedule(
        schedule_id,
        Schedule(
            action=ScheduleActionStartWorkflow(
                GreetingWorkflow.run,
                name,
                id=workflow_id_for(schedule_id),
                task_queue=TASK_QUEUE,
            ),
            spec=ScheduleSpec(
                # Fire every minute.
                intervals=[ScheduleIntervalSpec(every=timedelta(minutes=1))]
            ),
            state=ScheduleState(
                note=f"Input encrypted with key '{active_key_id}'.",
            ),
        ),
    )
    print(
        f"Created schedule '{schedule_id}'. Its input ('{name}') was encrypted "
        f"with the active key '{active_key_id}', and it will start "
        f"'{workflow_id_for(schedule_id)}' every minute."
    )


async def reencrypt(client: Client, schedule_id: str) -> None:
    active_key_id = EncryptionCodec().active_key_id
    handle = client.get_schedule_handle(schedule_id)

    async def do_update(input: ScheduleUpdateInput) -> ScheduleUpdate:
        action = input.description.schedule.action
        assert isinstance(action, ScheduleActionStartWorkflow)

        # When a schedule is described, its args come back as *raw*,
        # already-encrypted Payload objects (still encrypted with whatever key
        # was active when the input was last set). If we returned the schedule
        # untouched, the update would pass those payloads through verbatim and
        # they would stay encrypted with the OLD key -- retiring that key would
        # then break the schedule the next time it fires.
        #
        # To re-encrypt, we decode the raw payloads back into plain values
        # (the codec can still decrypt them as long as the old key remains in
        # the registry) and assign them as the new args. Because they are now
        # plain values rather than Payload objects, the client re-encodes them
        # with the CURRENT active key when the update is sent. Note that we do
        # not need to know the original input to do this.
        decoded_args = await client.data_converter.decode(list(action.args))
        action.args = decoded_args

        input.description.schedule.state.note = (
            f"Input re-encrypted with key '{active_key_id}'."
        )
        return ScheduleUpdate(schedule=input.description.schedule)

    await handle.update(do_update)
    print(
        f"Updated schedule '{schedule_id}': input re-encrypted with the active "
        f"key '{active_key_id}'. Any older key is now safe to retire."
    )


async def _describe_line(client: Client, schedule_id: str) -> str:
    """Return a one-line summary of a schedule's input key and decodability."""
    handle = client.get_schedule_handle(schedule_id)
    desc = await handle.describe()
    action = desc.schedule.action
    if not isinstance(action, ScheduleActionStartWorkflow):
        return f"{schedule_id}: (not a start-workflow schedule)"

    # The described args are raw, encrypted payloads. The key ID lives in the
    # payload metadata and can be read WITHOUT decoding -- so we can see which
    # key a schedule depends on even after that key has been retired.
    key_ids = [
        p.metadata.get("encryption-key-id", b"<none>").decode() for p in action.args
    ]
    # Decoding, on the other hand, requires the key to still be in the registry.
    # If it has been retired, surface the failure instead of crashing.
    try:
        decoded = await client.data_converter.decode(list(action.args))
        status = f"OK, decoded={decoded}"
    except Exception as e:
        status = f"CANNOT DECODE ({e})"
    return f"{schedule_id}: key(s)={key_ids} -> {status}"


async def describe(client: Client, schedule_id: str) -> None:
    print(await _describe_line(client, schedule_id))


async def list_all(client: Client) -> None:
    active_key_id = EncryptionCodec().active_key_id
    print(f"Active key: '{active_key_id}'\n")
    ids = [d.id async for d in await client.list_schedules()]
    if not ids:
        print("(no schedules)")
        return
    for schedule_id in sorted(ids):
        print(await _describe_line(client, schedule_id))


async def delete(client: Client, schedule_id: str) -> None:
    await client.get_schedule_handle(schedule_id).delete()
    print(f"Deleted schedule '{schedule_id}'.")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["create", "reencrypt", "describe", "list", "delete"],
        help=(
            "create: make a schedule firing every minute with encrypted input; "
            "reencrypt: re-encrypt one schedule's input with the current active "
            "key (run after rotating ENCRYPTION_ACTIVE_KEY_ID); "
            "describe: show which key one schedule's input is encrypted with and "
            "whether it can still be decoded; "
            "list: describe every schedule (shows which ones still depend on a "
            "retired key); "
            "delete: remove one schedule"
        ),
    )
    parser.add_argument(
        "--schedule-id",
        default=DEFAULT_SCHEDULE_ID,
        help=(
            "Schedule ID for create/reencrypt/describe/delete. Use distinct IDs "
            f"to run multiple schedules. Default: {DEFAULT_SCHEDULE_ID}"
        ),
    )
    parser.add_argument(
        "--name",
        default="Temporal",
        help="Workflow input to greet (used by 'create'). Default: Temporal",
    )
    args = parser.parse_args()

    client = await connect()
    if args.action == "create":
        await create(client, args.schedule_id, args.name)
    elif args.action == "reencrypt":
        await reencrypt(client, args.schedule_id)
    elif args.action == "describe":
        await describe(client, args.schedule_id)
    elif args.action == "list":
        await list_all(client)
    elif args.action == "delete":
        await delete(client, args.schedule_id)


if __name__ == "__main__":
    asyncio.run(main())
