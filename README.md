# Monitoring library

Library contains several utility classes that help with building monitoring scripts.

- *Worker*, synchronous, thread-backed worker processing tasks (lambdas) inserted to the queue
- *AsyncWorker*, asynchronous worker processing coroutines enqueued to the task queue
- *FiFoComm*, for client-server communication via named pipes (daemon vs notifier comm), use JWT protection (not included)
- *TcpComm*, for client-server communication via TCP, use JWT protection (not included)
- *NotifyEmail*, helper for sending notification emails via SMTP server (gmail tested)
- *TelegramBot*, helper for sending notifications via Telegram, receive messages, send messages
  - `start_with_retry()` keeps trying in the background when the start fails, e.g., the network is not up yet
  - failed sends are retried, messages over the Telegram limit are sent in parts
  - unknown commands from allowed users in private chats are answered with the help
- *Mute*, mutes notifications for a time such as `30s`, `10m`, `2h` or `1d`
- *FlapFilter*, decides which state changes to report: silences a flapping item until it is stable again


## Development

Install pre-commit hooks defined by `.pre-commit-config.yaml`

```shell
pip3 install -U pre-commit
pre-commit install
```

Auto fix
```shell
pre-commit run --all-files
```

Plugin version update
```shell
pre-commit autoupdate
```
