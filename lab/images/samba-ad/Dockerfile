# The Samba AD domain controller of the lab (docs/design/connector-lab.md), built by lab/up.sh and loaded into kind.
# The base is Fedora, Red Hat's upstream: the hardened image family of ADR 0005 carries no samba package, and UBI 9's
# filtered repositories do not either (docs/dependencies.md). The lab is dev only and never ships.
FROM registry.fedoraproject.org/fedora:45@sha256:b571f8318700a0331728b1fa24514db4dc9239f026ecf6408a89d29fdcf67bfa
# Fedora 45 splits samba: samba-dc carries the combined daemon and the AD DC modules, samba-tools the
# samba-tool of the provisioning, samba-client the LDAP tools.
RUN dnf install -y --setopt=install_weak_deps=False samba-dc samba-tools samba-client && dnf clean all
COPY entrypoint.sh /usr/local/bin/lab-samba-entrypoint
EXPOSE 389 636
# The controller runs as root: it writes its database under /var/lib/samba and serves LDAPS on 636. The lab namespace
# enforces no pod security policy (kind does not by default).
ENTRYPOINT ["/usr/local/bin/lab-samba-entrypoint"]
