#!/usr/bin/env bash
# Bring the connector lab up (docs/design/connector-lab.md): a kind cluster with Cairn from its Helm chart, a Samba
# AD domain controller, a vcsim vCenter simulator, the lab estate, and the three sources registered in Cairn.
# Everything lives in the kind cluster: one command down (`lab/down.sh`) removes it all.
#
#   lab/up.sh            build the images, create the cluster, install, seed, register the sources
#   lab/up.sh scenarios  the stack is up already: run lab/scenarios.py
#
# Tools: kind, kubectl, helm, openssl, python3 (3.14 or later) and docker (on NixOS:
# `nix-shell -p kind kubectl kubernetes-helm openssl python314 docker`).
set -euo pipefail
# shellcheck source=lab/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

lab_need kind kubectl helm openssl python3 docker
python3 -c 'import sys; sys.exit(sys.version_info < (3, 14))' || {
	echo "lab: python3 is older than 3.14; install Python 3.14 (on NixOS, the package python314)" >&2
	exit 1
}

CAIRN_IMAGE=cairn-api:lab
SAMBA_IMAGE=cairn-lab-samba-ad:latest
CHECK_IMAGE="$(lab_check_image_tag)"
NODE_IMAGE=docker.io/kindest/node:v1.37.0@sha256:a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5

if [[ "${1:-}" == scenarios ]]; then
	exec python3 "$LAB_ROOT/lab/scenarios.py"
fi
[[ $# -eq 0 ]] || {
	echo "usage: lab/up.sh [scenarios]" >&2
	exit 1
}

echo "==> the images"
docker image inspect "$CHECK_IMAGE" >/dev/null 2>&1 || {
	echo "building the check image $CHECK_IMAGE (the vcsim and the Python tools of the lab)"
	docker build -t "$CHECK_IMAGE" -f "$LAB_ROOT/ci/Dockerfile" "$LAB_ROOT/ci"
}
# Built on every run (the layer cache makes it fast): their tags do not change with the code, so an image that is
# there may be an old Cairn.
docker build -t "$CAIRN_IMAGE" -f "$LAB_ROOT/deploy/Dockerfile" "$LAB_ROOT"
docker build -t "$SAMBA_IMAGE" "$LAB_ROOT/lab/images/samba-ad"

echo "==> the kind cluster $LAB_CLUSTER"
# Not grep -q: it stops at the first match, and the broken pipe would read as "no cluster".
kind get clusters 2>/dev/null | grep -x "$LAB_CLUSTER" >/dev/null ||
	kind create cluster --name "$LAB_CLUSTER" --image "$NODE_IMAGE" --wait 120s
for image in "$CHECK_IMAGE" "$CAIRN_IMAGE" "$SAMBA_IMAGE"; do
	kind load docker-image "$image" --name "$LAB_CLUSTER"
done
# Always lab_kubectl and --kube-context: the current context may be another cluster, or change while this runs.
lab_kubectl get namespace "$LAB_NAMESPACE" >/dev/null 2>&1 || lab_kubectl create namespace "$LAB_NAMESPACE"

echo "==> the lab CA, the secrets and the seed files"
bash "$LAB_ROOT/lab/ca.sh"
lab_kubectl create secret generic cairn-lab-secrets \
	--from-literal=SAMBA_ADMIN_PASSWORD="$LAB_AD_BIND_PASSWORD" \
	--from-literal=VC_USER="$LAB_VC_USER" \
	--from-literal=VC_PASSWORD="$LAB_VC_PASSWORD" \
	--from-literal=CAIRN_SECRET_AD_BIND="$LAB_AD_BIND_PASSWORD" \
	--from-literal=CAIRN_SECRET_VCENTER="$LAB_VC_PASSWORD" \
	--from-literal=CAIRN_SECRET_KUBERNETES=placeholder \
	--dry-run=client -o yaml | lab_kubectl apply -f -
# The CA travels with the server certificate: ldapsrv refuses to start without a ca file it can read.
lab_kubectl create secret generic samba-ad-tls \
	--from-file=tls.crt="$LAB_CA_DIR/samba-ad.crt" --from-file=tls.key="$LAB_CA_DIR/samba-ad.key" \
	--from-file=ca.pem="$LAB_CA_DIR/ca.pem" \
	--dry-run=client -o yaml | lab_kubectl apply -f -
lab_kubectl create secret generic vcsim-tls \
	--from-file=tls.crt="$LAB_CA_DIR/vcsim.crt" --from-file=tls.key="$LAB_CA_DIR/vcsim.key" \
	--dry-run=client -o yaml | lab_kubectl apply -f -
lab_kubectl create configmap lab-ca --from-file=ca.pem="$LAB_CA_DIR/ca.pem" \
	--dry-run=client -o yaml | lab_kubectl apply -f -
lab_kubectl create configmap cairn-lab-seed --from-file="$LAB_ROOT/lab/seed" \
	--dry-run=client -o yaml | lab_kubectl apply -f -

echo "==> the database (the dev chart, the same image the deploy pins)"
postgres_image="$(sed -n 's/^POSTGRES_SOURCE_DEFAULT="\(.*\)"/\1/p' "$LAB_ROOT/deploy/targets/openshift/deploy")"
# 999 is the uid of the postgres user of the hardened image; kind has no SCC to inject a numeric uid, so the lab
# sets it itself (the chart takes it as a value; on OpenShift the SCC still does the job).
helm upgrade --install cairn-db "$LAB_ROOT/deploy/helm/cairn-dev-postgres" --kube-context "kind-$LAB_CLUSTER" \
	--namespace "$LAB_NAMESPACE" --set-string "image=$postgres_image" \
	--set runAsUser=999 --set fsGroup=999 --wait --timeout 5m

echo "==> Cairn (the chart of the repository, the lab values)"
helm upgrade --install cairn "$LAB_ROOT/deploy/helm/cairn" --kube-context "kind-$LAB_CLUSTER" \
	--namespace "$LAB_NAMESPACE" -f "$LAB_ROOT/lab/values.yaml" --wait --timeout 5m

echo "==> the simulators and the estate"
render() {
	sed -e "s|__CHECK_IMAGE__|$CHECK_IMAGE|g" \
		-e "s|__SAMBA_IMAGE__|$SAMBA_IMAGE|g" \
		-e "s|__LAB_NAMESPACE__|$LAB_NAMESPACE|g" \
		-e "s|__LAB_REALM__|$LAB_REALM|g" \
		-e "s|__LAB_DOMAIN__|$LAB_DOMAIN|g" \
		-e "s|__LAB_VC_USER__|$LAB_VC_USER|g" \
		-e "s|__LAB_AD_BIND_USER__|$LAB_AD_BIND_USER|g"
}
# Not lab_kubectl: the estate has objects in the namespaces health and retail, and its -n would refuse them.
for manifest in samba-ad vcsim k8s-reader estate; do
	render <"$LAB_ROOT/lab/manifests/$manifest.yaml" | kubectl --context "kind-$LAB_CLUSTER" apply -f -
done

echo "==> the secrets of the connectors in the pods (the CA, and every CAIRN_SECRET_* variable)"
patch='[
 {"op": "add", "path": "/spec/template/spec/containers/0/envFrom", "value": [{"secretRef": {"name": "cairn-lab-secrets"}}]},
 {"op": "add", "path": "/spec/template/spec/containers/0/volumeMounts", "value": [
  {"name": "lab-ca", "mountPath": "/etc/cairn-lab", "readOnly": true}]},
 {"op": "add", "path": "/spec/template/spec/volumes", "value": [{"name": "lab-ca", "configMap": {"name": "lab-ca"}}]}
]'
for deployment in cairn-api cairn-worker; do
	lab_kubectl patch deployment "$deployment" --type=json -p "$patch"
	lab_kubectl rollout status deployment/"$deployment" --timeout 5m
done

echo "==> the seed job (the vcsim inventory and the directory estate)"
# ca.sh regenerates the CA and every certificate on each run, and a secret update does not restart the pods that mount
# it: a re-run would leave the simulators serving the previous run's certificates, which the new CA no longer signs.
# Restart them so they load the current ones before the seed (and the connectors) verify them against the new CA.
for deployment in samba-ad vcsim; do
	lab_kubectl rollout restart deployment/"$deployment"
done
for deployment in samba-ad vcsim; do
	lab_kubectl rollout status deployment/"$deployment" --timeout 5m
done
# The restart above gives samba a fresh domain, and a Job is immutable: a job left over from the previous run (failed
# or completed) would not re-run against it, so delete it and let the apply create a new one that seeds the fresh lab.
lab_kubectl delete job cairn-lab-seed --ignore-not-found
render <"$LAB_ROOT/lab/manifests/seed-job.yaml" | lab_kubectl apply -f -
lab_kubectl wait --for=condition=complete job/cairn-lab-seed --timeout=10m || {
	echo "lab: the seed job did not end; its last lines:" >&2
	lab_kubectl logs job/cairn-lab-seed --tail=20 >&2
	exit 1
}

echo "==> the token of the cluster reader in the secrets of the connectors"
token="$(lab_kubectl get secret cairn-lab-k8s-token -o jsonpath='{.data.token}')"
lab_kubectl patch secret cairn-lab-secrets \
	--type=json -p "[{\"op\": \"replace\", \"path\": \"/data/CAIRN_SECRET_KUBERNETES\", \"value\": \"$token\"}]"
for deployment in cairn-api cairn-worker; do
	lab_kubectl rollout restart deployment/"$deployment"
	lab_kubectl rollout status deployment/"$deployment" --timeout 5m
done

echo "==> the organizations, the sources and the owner rules"
python3 "$LAB_ROOT/lab/setup.py"

cat <<EOF

The lab is up.

  lab/expose.sh              # the UI on http://127.0.0.1:8080
  python3 lab/scenarios.py   # check the estate (AC1 to AC6)
  lab/down.sh                # delete the cluster and the generated CA
EOF
