# Writing a Kubernetes app template

For developers. Users' guide to templates: [templates](../kubernetes/templates.md).

A template is a YAML file in `backend/mcui/kubernetes/templates/`, named after its `id`.
The files there are examples, and `backend/mcui/kubernetes/templates.py` describes the
format. In short:

- **`icon`:** a file name from [dashboard-icons](https://github.com/homarr-labs/dashboard-icons)
  (`node-red.svg`, `ghost.png`); run `.venv/bin/python scripts/template_icons.py` to fetch
  it into `frontend/public/template-icons/` (it refuses SVGs with scripts). None: the
  card shows the name's first letter.
- **`category`** (required): one of `CATEGORIES` in `templates.py`, its group in the
  gallery (D116). **`tested`:** `end-to-end`, `deployed` or `untried` (the default), said
  on its card: move it on only when it's true. **`community`:** who maintains its images
  when it isn't the software's own makers (e.g. `itzg (not Mojang)`); leave it out for
  official images.
- **`questions`:** kinds `text`, `password`, `host`, `size`, `share`, `bool`, `address`
  and `agree`, with `default`, `required`, `help`, and `when` naming a tick question.
  An **`agree`** question is a licence the software asks the user to accept (an EULA),
  with its `link` (https): always asked, never ticked for the user, needed to deploy, and
  listed in the template's audit entry. It takes no `default`, and isn't a condition
  (it's always ticked): set the variable that accepts the licence unconditionally.
- **`secrets`:** stack secrets generated when missing.
- **`https: true`** if a host name needs HTTPS.
- **A password an app wants hashed** (Node-RED's admin, a registry's htpasswd): an env
  entry with `answer:` and `hash: bcrypt`. Its bcrypt hash goes into the app's
  write-only secret values. Never put a password in `files`: a config file is readable
  by anyone who can see the project.
- **`apps`**, in order, each as the deploy form has it: `name`, `image`, `env` (`value`,
  `secret` for a stack secret, or `answer` for a password question), `ports` (`port`,
  `protocol`, `name`, `host`, `public`), `address`, `volume` (`path`, `size`, `claim`,
  `class`, `seed`: a share question's answer, whose files are copied into the new volume
  once, before the first start, only while it's empty; `owner`: `uid` or `uid:gid` the
  new volume's top folder is given to before the app starts, for an image that runs as
  its own user, such as Grafana's 472. Both are for a new volume only, never a `claim`.
  There's deliberately no pod-wide `fsGroup`: Kubernetes would apply it to read-write NFS
  shares too, changing files on the NAS), `mounts` (`claim`, `path`, `read_only`), `check` (`tcp`, or `port` and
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
