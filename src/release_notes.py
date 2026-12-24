"""Local, translated release highlights, available offline from the main menu."""
from gi.repository import Adw, Gtk

from build_info import BUILD_VERSION
from i18n import _


def highlights():
    return (
        (_("Playlists in the Effect Library"),
         _("Choose a playlist above the grid. Add effects and rearrange them without leaving the library.")),
        (_("Previews for each display"),
         _("Switch displays to see each effect on the artwork you chose for that screen.")),
        (_("The whole photo in ASCII"),
         _("The converter now fits the entire photo unless you choose to crop it.")),
        (_("Christmas artwork"),
         _("New installations start with two Christmas trees. Your saved artwork stays in place.")),
        (_("Background colors"),
         _("You can save a background color even if you have no active playlist.")),
    )


def install_banner(window, toolbar, config_dir):
    marker = config_dir / "seen-release"
    try:
        unseen = marker.read_text(encoding="utf-8").strip() != BUILD_VERSION
    except (OSError, UnicodeError):
        unseen = True
    banner = Adw.Banner(title=_("ASCII Saver {version} is here!").format(version=BUILD_VERSION),
                        button_label=_("See What’s New"))
    toolbar.add_top_bar(banner)
    window.release_banner = banner

    def refresh(*_args):
        banner.set_revealed(unseen and window.sections.get_visible_child_name() == "home")

    def show(*_args):
        nonlocal unseen
        release_dialog().present(window)
        unseen = False
        refresh()
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(BUILD_VERSION + "\n", encoding="utf-8")
        except OSError:
            pass  # The notes remain available with a read-only profile.

    window.show_release_notes = show
    banner.connect("button-clicked", show)
    window.sections.connect("notify::visible-child-name", refresh)
    refresh()


def release_dialog():
    title = _("What’s New in {version}?").format(version=BUILD_VERSION)
    dialog = Adw.Dialog(title=title, content_width=460, follows_content_size=True)
    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar(show_title=False))
    scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                propagate_natural_width=True, max_content_width=460,
                                propagate_natural_height=True)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                   margin_start=32, margin_end=32, margin_top=6, margin_bottom=12)
    heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    heading.append(Gtk.Label(label=title, wrap=True, justify=Gtk.Justification.CENTER,
                             css_classes=["title-1"]))
    heading.append(Gtk.Label(label=_("Released December 24, 2026"), css_classes=["dim-label"]))
    body.append(heading)
    for name, description in highlights():
        group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        group.append(Gtk.Label(label=name, wrap=True, xalign=0, css_classes=["heading"]))
        group.append(Gtk.Label(label=description, wrap=True, xalign=0,
                               max_width_chars=46))
        body.append(group)
    link = Gtk.LinkButton(uri=f"https://github.com/JustAdreamerFL/ascii-saver/releases/tag/v{BUILD_VERSION}",
                          halign=Gtk.Align.CENTER, css_classes=["pill"])
    label = Gtk.Box(spacing=8)
    label.append(Gtk.Label(label=_("Full Release Notes")))
    label.append(Gtk.Image(icon_name="external-link-symbolic"))
    link.set_child(label)
    link.set_margin_top(8)
    link.set_margin_bottom(20)
    toolbar.add_bottom_bar(link)
    scroll.set_child(body)
    toolbar.set_content(scroll)
    dialog.set_child(toolbar)
    return dialog