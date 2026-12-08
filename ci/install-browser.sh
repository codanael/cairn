#!/usr/bin/env bash
# install-browser.sh: install headless Chromium and its system libraries in the check image (ci/Dockerfile).
#
# Used only at image build time, as root. The end-to-end UI tests (tests/test_e2e_ui.py) need it; the shipped image
# (deploy/Dockerfile) never contains it.
#
# 1. Libraries that the hardened image repositories have are installed with dnf, by soname.
# 2. The others (atk, at-spi, some X11 libraries, libgbm) and one font are not in those repositories. They are
#    installed from the Red Hat UBI 10 repositories into a separate root, and only the files the host lacks are
#    copied: libraries to $BROWSER_LIBS (on LD_LIBRARY_PATH), fonts and their configuration to the usual places.
# 3. Playwright downloads the browser (PLAYWRIGHT_DOWNLOAD_HOST can point to an internal mirror).
# 4. The build fails if a library is still missing or too old, or if no font is found.
set -euo pipefail

: "${PLAYWRIGHT_BROWSERS_PATH:?}" "${BROWSER_LIBS:?}"
UBI_URL="${UBI_URL:-https://cdn-ubi.redhat.com/content/public/ubi/dist/ubi10/10/x86_64}"
# Red Hat release key 2, release key 4 (post-quantum, signs RHEL 10.1 and later) and auxiliary key 3, as listed on
# https://access.redhat.com/security/team/key/. Packages are signed with several keys; rpm checks every signature.
# After the install, the imported keys must be exactly these (see `pinned` below). Fingerprints:
#   release key 2   567E347AD0044ADE55BA8A5F199E2F91FD431D51
#   release key 4   FCD355B305707A62DA143AB6E422397E50FE8467A2A95343D246D6276AFEDF8F
#   auxiliary key 3 7E4624258C406535D56D6F135054E4A45A6340B3
# UBI_URL and UBI_KEYS are build arguments, so an internal mirror can serve both.
keys=https://www.redhat.com/security/data
UBI_KEYS="${UBI_KEYS:-$keys/fd431d51.txt $keys/6afedf8f.txt $keys/5a6340b3.txt}"

# Every library the browser binary links to (readelf -d ... | grep NEEDED, minus glibc and libgcc), and libatomic,
# which the Node.js runtime bundled in the playwright package needs.
needed=(
	libatomic.so.1
	libglib-2.0.so.0 libgobject-2.0.so.0 libgio-2.0.so.0 libnss3.so libnssutil3.so libsmime3.so libnspr4.so
	libatk-1.0.so.0 libatk-bridge-2.0.so.0 libatspi.so.0 libdbus-1.so.3 libX11.so.6 libXcomposite.so.1
	libXdamage.so.1 libXext.so.6 libXfixes.so.3 libXrandr.so.2 libgbm.so.1 libexpat.so.1 libxcb.so.1
	libxkbcommon.so.0 libudev.so.1 libasound.so.2
)
provides=()
for so in "${needed[@]}"; do
	provides+=("$so()(64bit)")
done
dnf_opts=(-y --setopt=install_weak_deps=False --setopt=retries=10 --setopt=timeout=60 --setopt=minrate=10k)

# 1. From the hardened repositories: what they have.
available=()
for p in "${provides[@]}"; do
	found="$(dnf repoquery -q --whatprovides "$p")" # a dnf failure stops the build here
	if [[ -n "$found" ]]; then
		available+=("$p")
	fi
done
if ((${#available[@]})); then
	dnf install "${dnf_opts[@]}" "${available[@]}"
fi

# 2. From UBI 10, in a separate root: the rest, and a font.
root=/tmp/ubi-root
repos=/tmp/ubi-repos
mkdir -p "$root" "$repos"
for repo in baseos appstream; do
	cat >"$repos/ubi-10-$repo.repo" <<EOF
[ubi-10-$repo]
name=Red Hat UBI 10 $repo
baseurl=$UBI_URL/$repo/os/
gpgcheck=1
gpgkey=$UBI_KEYS
EOF
done
dnf install "${dnf_opts[@]}" --installroot="$root" --releasever=10 --setopt=reposdir="$repos" \
	"${provides[@]}" bash glibc-common fontconfig dejavu-sans-fonts

# The keys rpm imported must be the pinned ones, by full fingerprint (rpm 6 gives it as the version of gpg-pubkey).
pinned=" 567e347ad0044ade55ba8a5f199e2f91fd431d51 fcd355b305707a62da143ab6e422397e50fe8467a2a95343d246d6276afedf8f 7e4624258c406535d56d6f135054e4a45a6340b3 "
for key in $(rpm --root "$root" -q gpg-pubkey --qf '%{version}\n'); do
	if [[ "$pinned" != *" ${key,,} "* ]]; then
		echo "install-browser: unexpected signing key $key" >&2
		exit 1
	fi
done

mkdir -p "$BROWSER_LIBS"
present() { [[ -e "/usr/lib64/$1" || -e "/lib64/$1" ]]; }
for so in "${needed[@]}"; do
	present "$so" && continue
	# The library and what it links to, resolved inside the UBI root.
	paths=("/usr/lib64/$so")
	while read -r line; do
		if [[ "$line" =~ "=> "(/[^ ]+) ]]; then
			paths+=("${BASH_REMATCH[1]}")
		fi
	done < <(chroot "$root" ldd "/usr/lib64/$so")
	for path in "${paths[@]}"; do
		name="${path##*/}"
		present "$name" || cp -Ln "$root$path" "$BROWSER_LIBS/$name"
	done
done
# The browser has its own copy of fontconfig: it needs only /etc/fonts and font files.
if [[ ! -e /etc/fonts/fonts.conf ]]; then
	mkdir -p /etc/fonts
	cp -a "$root/etc/fonts/." /etc/fonts/
fi
if ! ls /usr/share/fonts/*/* >/dev/null 2>&1; then
	mkdir -p /usr/share/fonts
	cp -a "$root/usr/share/fonts/." /usr/share/fonts/
fi
rm -rf "$root" "$repos"
dnf clean all

# 3. The browser.
python3 -m playwright install chromium-headless-shell
chmod -R a+rX "$PLAYWRIGHT_BROWSERS_PATH" "$BROWSER_LIBS"

# 4. Checks, with the LD_LIBRARY_PATH the tests use.
binaries=("$PLAYWRIGHT_BROWSERS_PATH"/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell)
if ((${#binaries[@]} != 1)) || [[ ! -x "${binaries[0]}" ]]; then
	echo "install-browser: expected one browser, found: ${binaries[*]}" >&2
	exit 1
fi
binary="${binaries[0]}"
libs="$(ldd "$binary" 2>&1)"
if grep -E 'not found|version' <<<"$libs"; then
	echo "install-browser: the browser still lacks the libraries above" >&2
	exit 1
fi
ls /usr/share/fonts/*/* >/dev/null
echo "install-browser: $binary ready; extra libraries:" "$BROWSER_LIBS"/*
