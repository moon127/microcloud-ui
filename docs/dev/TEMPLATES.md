# Writing a Kubernetes app template

For developers. Users' guide to templates: [templates](../kubernetes/templates.md).

A template is a YAML file in `backend/mcui/kubernetes/templates/`, named after its `id`.
The twelve files are examples, and `backend/mcui/kubernetes/templates.py` describes the
format. In short:

- **`questions`:** kinds `text`, `password`, `host`, `size`, `share`, `bool` and
  `address`, with `default`, `required`, `help`, and `when` naming a tick question.
- **`secrets`:** stack secrets generated when missing.
- **`https: true`** if a host name needs HTTPS.
- **`apps`**, in order, each as the deploy form has it: `name`, `image`, `env` (`value`,
  `secret` for a stack secret, or `answer` for a password question), `ports` (`port`,
  `protocol`, `name`, `host`, `public`), `address`, `volume` (`path`, `size`, `claim`,
  `class`), `mounts` (`claim`, `path`, `read_only`), `check` (`tcp`, or `port` and
  `path`), `command`, `args`, `cpu`, `memory`, `replicas`.
- **`{{id}}`** puts an answer in: env values, port host names, the address, a volume's size
  and claim, a mount's claim, the command and args. A password never goes in a slot (it
  would be in plain sight), only as `answer:`.
- **`when` / `unless`** (a question, or `_tls` for HTTPS) leave out apps, variables, ports
  and mounts.
- Bump its **`version`** when it changes.

`make test` loads every template and runs it through the deploy form's checks, so a mistake
shows there. Templates ship inside the app: on a bundle or container install, a new one
means building the app again.
