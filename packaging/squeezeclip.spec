# Built by packaging/build-rpm.sh (which passes the version):
#   rpmbuild -bb --define "squeezeclip_version X.Y.Z" \
#            --define "squeezeclip_src DIR" squeezeclip.spec
%global app_id org.squeezeclip.SqueezeClip

Name:           squeezeclip
Version:        %{squeezeclip_version}
Release:        1%{?dist}
Summary:        Safe, bounded image, video, and PDF optimization
License:        MIT
URL:            https://github.com/brent-holden/squeezeclip
BuildArch:      noarch

BuildRequires:  desktop-file-utils
Requires:       python3 >= 3.11
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
# The engines are optional at runtime: the app and CLI report a missing
# dependency per media type instead of refusing to start.
Recommends:     ImageMagick
Recommends:     ffmpeg-free
Recommends:     ghostscript

%description
SqueezeClip optimizes images, videos, and PDFs without ever modifying the
originals. It provides a GTK4/libadwaita drop zone, a headless command-line
interface, and an optional watched folder. ImageMagick, ffmpeg, and
Ghostscript do the encoding; outputs are published atomically with no-clobber
names, and the default policy refuses to publish a larger file.

%prep

%build

%install
%{squeezeclip_src}/packaging/stage.sh %{buildroot}
desktop-file-validate %{buildroot}%{_datadir}/applications/%{app_id}.desktop

%files
%license %{_datadir}/licenses/squeezeclip/LICENSE
%{_bindir}/squeezeclip
%{_datadir}/squeezeclip/
%{_datadir}/applications/%{app_id}.desktop
%{_datadir}/icons/hicolor/scalable/apps/%{app_id}.svg
%{_datadir}/metainfo/%{app_id}.metainfo.xml

%changelog
* %{squeezeclip_date} Brent Holden <brent.holden@gmail.com> - %{squeezeclip_version}-1
- SqueezeClip %{squeezeclip_version}; see
  https://github.com/brent-holden/squeezeclip/releases