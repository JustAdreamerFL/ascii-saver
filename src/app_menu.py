"""GNOME HIG primary menu, help, keyboard shortcuts and component details.

The module owns auxiliary windows and keeps the dashboard/settings independent
from the implementation of About and diagnostics dialogs.
"""
from __future__ import annotations

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gio, Pango, Gdk

from build_info import BUILD_VERSION
from build_channel import development_build
from component_versions import collect_versions, troubleshooting_report
from i18n import _, N_


SHORTCUTS = (
    (N_('Preferences'), '<Primary>comma'),
    (N_('Keyboard Shortcuts'), '<Primary>question'),
    (N_('Help'), 'F1'),
    (N_('Main Menu'), 'F10'),
    (N_('Close Window'), '<Primary>w'),
    (N_('Quit'), '<Primary>q'),
)


def primary_menu() -> Gio.Menu:
    menu = Gio.Menu()
    system = Gio.Menu()
    system.append(_('System Information & Diagnostics'), 'app.components')
    menu.append_section(None, system)
    # Tools are available together on the Preferences > Tools page.
    standard = Gio.Menu()
    standard.append(_('Preferences'), 'app.preferences')
    standard.append(_('Keyboard Shortcuts'), 'app.shortcuts')
    standard.append(_('Help'), 'app.help')
    standard.append(_('About ASCII Saver'), 'app.about')
    menu.append_section(None, standard)
    session = Gio.Menu()
    session.append(_('Quit'), 'app.quit')
    menu.append_section(None, session)
    return menu


def new_main_menu_button() -> Gtk.MenuButton:
    button = Gtk.MenuButton(icon_name='open-menu-symbolic')
    button.set_tooltip_text(_('Main Menu'))
    button.set_menu_model(primary_menu())
    return button


def _window(parent, title: str, width: int = 580, height: int = 480):
    # These are application dialogs, not independent non-modal windows.
    # Esc works on both GNOME and KDE even if the compositor does not
    # provide a close titlebar button for the transient window.
    win = Adw.Window(title=title, transient_for=parent, modal=True)
    win.set_default_size(width, height)
    key_controller = Gtk.EventControllerKey()
    def on_key_pressed(_controller, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            win.close()
            return True
        return False
    key_controller.connect('key-pressed', on_key_pressed)
    win.add_controller(key_controller)
    toolbar = Adw.ToolbarView()
    header = Adw.HeaderBar()
    # Adw.HeaderBar already adds the standard close button to modal windows.
    # Do not pack another Close button alongside it. Escape is handled above.
    toolbar.add_top_bar(header)
    page = Adw.PreferencesPage()
    scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    scroller.set_child(page)
    toolbar.set_content(scroller)
    win.set_content(toolbar)
    return win, page, header


def _row(group, title: str, subtitle: str, value: str | None = None):
    row = Adw.ActionRow(title=title, subtitle=subtitle)
    if value is not None:
        label = Gtk.Label(label=value, selectable=True, xalign=1)
        label.add_css_class('dim-label')
        label.set_ellipsize(Pango.EllipsizeMode.END)
        row.add_suffix(label)
    group.add(row)
    return row


def show_components(parent):
    from diagnostics_view import DiagnosticsWindow
    win = DiagnosticsWindow(parent)
    win.present()
    return win


def show_about(parent):
    versions = collect_versions()
    development = development_build()
    application_name = 'ASCII Saver (Development)' if development else 'ASCII Saver'
    version = f'{BUILD_VERSION} (development)' if development else BUILD_VERSION
    comments = _('Terminal-effect screensaver for GNOME and KDE Plasma.')
    if development:
        comments += ' ' + _('Development build from a source installation.')
    if hasattr(Adw, 'AboutDialog'):
        dialog = Adw.AboutDialog()
        dialog.set_application_name(application_name)
        dialog.set_application_icon('com.github.justadreamerfl.asciisaver')
        dialog.set_version(version)
        dialog.set_comments(comments)
        dialog.set_debug_info(troubleshooting_report(versions))
        dialog.set_debug_info_filename('ascii-saver-components.txt')
        dialog.present(parent)
        return dialog
    dialog = Gtk.AboutDialog(transient_for=parent, modal=True)
    dialog.set_program_name(application_name)
    dialog.set_version(version)
    dialog.set_comments(comments + '\n\n' + troubleshooting_report(versions))
    dialog.present()
    return dialog


def show_shortcuts(parent):
    if hasattr(Adw, 'ShortcutsDialog'):
        dialog = Adw.ShortcutsDialog()
        section = Adw.ShortcutsSection.new(_('General'))
        for label, accel in SHORTCUTS:
            section.add(Adw.ShortcutsItem.new(_(label), accel))
        dialog.add(section)
        dialog.present(parent)
        return dialog
    win, page, _header = _window(parent, _('Keyboard Shortcuts'))
    group = Adw.PreferencesGroup(title=_('General'))
    for label, accel in SHORTCUTS:
        row = Adw.ActionRow(title=_(label))
        row.add_suffix(Gtk.ShortcutLabel(accelerator=accel))
        group.add(row)
    page.add(group)
    win.present()
    return win


def show_help(parent):
    win, page, _header = _window(parent, _('Help'))
    groups = (
        (N_('Getting started'), (
            (N_('Start Now'), N_('Launches the fullscreen screensaver. Move the mouse or press a key to dismiss it.')),
            (N_('Preview'), N_('Opens a persistent, resizable window that plays the full effect sequence.')),
            (N_('Home'), N_('Shows renderer and idle-watcher status, with activation, appearance, display and animation settings in the same window.')),
        )),
        (N_('Explore'), (
            (N_('Effect Library'), N_('A page of this window: browse all effects, enable or disable them, and preview an individual effect.')),
            (N_('Playlist Editor'), N_('A page of this window: choose which effects run and in what order.')),
            (N_('System Information & Diagnostics'), N_('Compare installed and running components, and run read-only installation checks.')),
        )),
    )
    for title, rows in groups:
        group = Adw.PreferencesGroup(title=_(title))
        for row_title, description in rows:
            _row(group, _(row_title), _(description))
        page.add(group)
    win.present()
    return win
