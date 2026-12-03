# MyGuy Infrastructure (Terraform)

Terraform for MyGuy's Akamai Cloud (Linode) infrastructure. State and variables live in **HCP Terraform** (organization `myGuy`, workspace `dev-myguy`). Server configuration and app deployment are done by Ansible (`../configuration_management`); see the root `README.md` for the full picture.

## What it creates

| Resource | Purpose |
| :--- | :--- |
| `linode_vpc.main` + subnet `10.0.0.0/24` | Private network between the two servers |
| `linode_instance.my_guy_instance` (`g6-nanode-1`, VPC `10.0.0.2`) | App server: nginx + WAF, API, store, chat, PostgreSQL, Redis |
| `linode_instance.zipkin_instance` (`g6-nanode-1`, VPC `10.0.0.3`) | Monitoring server: Prometheus, Loki, Grafana, Jaeger, blackbox prober. It has a public IP, but its firewall admits only the VPC |
| `linode_nodebalancer.main` | Public entry point; the domain's DNS `A` record points here |
| NodeBalancer config `:80` (HTTP mode) | Health-checks `/healthcheck/` expecting body `healthcheck`; adds `X-Forwarded-For` |
| NodeBalancer config `:443` (TCP, **PROXY protocol v2**) | TLS passthrough; nginx must listen with `proxy_protocol` |
| `linode_firewall.my_firewall` | App server: 80, 443, 22 public; from the VPC only: node_exporter (9100), Falco (8765), app counts (9464–9465) and the podman exporter (9882) |
| `linode_firewall.zipkin_firewall` | Monitoring server: Jaeger (OTLP 4318, UI 16686), Prometheus, Loki, Grafana, SSH — VPC only |

Outputs include `instance_ip_address`, `nodebalancer_ipv4` and `zipkin_vpc_ip` (the monitoring server).

## Variables (set in the HCP Terraform workspace)

| Variable | Notes |
| :--- | :--- |
| `provider_token` | Akamai API token (sensitive). Needs **Linodes, NodeBalancers, Firewalls, VPCs, IPs: Read/Write** and **Events: Read** — without Events, instance create/delete fails with `401 ... not authorized to use this endpoint`. |
| `authorized_keys` | **Single-line SSH public key** (`ssh-ed25519 AAAA… comment`), installed for root. Validated: a private key or multi-line value fails at plan time. Its private half is the GitHub `dev` secret `SSH_PRIVATE_KEY`. |
| `root_password` | Root password (sensitive), used for the Akamai LISH console. |
| `region`, `infra_name`, `environment` | Defaults in `variables.tf`. |

## Running it

Normally through GitHub Actions: **Terraform** workflow (`.github/workflows/component.infra.tf.deploy.yml`) with `apply`. It is deliberately manual — review the plan first.

Locally (requires `terraform login` to HCP Terraform):

```sh
cd infra
terraform init
terraform plan
terraform apply
```

## Gotchas

- **Changing `authorized_keys` or the instance image replaces the servers.** Akamai applies keys only at creation. All data on them (including PostgreSQL) is lost; DNS keeps working because it points at the NodeBalancer.
- **NodeBalancer ↔ nginx are coupled.** The `:443` PROXY protocol setting and nginx's `listen 443 ssl proxy_protocol` must change together, and the `:80` health check must never be redirected — otherwise the NodeBalancer marks the server down and returns 503.
- **After servers are rebuilt**, run the **Run ansible** workflow with scope `full`, and clear old SSH host keys locally (`ssh-keygen -R <ip>`, `ssh-keygen -R 10.0.0.3`).
- **Destroy is irreversible.** It deletes both servers (PostgreSQL, store uploads, certificates, monitoring data) and the NodeBalancer, whose IP the DNS of `akalimu.com` and `myguy.work` points at. The scheduled workflow trigger (commented out) runs `destroy` too — check before enabling schedules.

## Tearing it down

Run the **Deploy infrastructure** workflow with action `destroy` and type `destroy dev` in *confirm*; without it the run stops before Terraform. It waits for any running application deploy (same `deploy-dev` lock), prints `terraform plan -destroy` (what it deletes), then destroys. Back up first if the data matters (`pg_dumpall` on the app server, and `store-uploads`).

To bring it back: run it with `apply`, point the domains' DNS at the new NodeBalancer IP (`terraform output nodebalancer_ipv4`), then **Run ansible** with scope `full` (it requests certificates once DNS resolves) and clear old SSH host keys (above).

## Unused legacy files

`environments/`, `envs/*.tfvars` and `scripts/setup.sh` come from an earlier staging/production design and are not used by the workflows. The real variable values are in the HCP Terraform workspace.
