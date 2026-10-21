from qt_ui import APP_STYLE, COLORS


def test_semantic_theme_colors_are_defined():
    required = {
        "text",
        "text_secondary",
        "text_selected",
        "text_hover",
        "text_disabled",
        "purple",
        "selection",
        "hover",
        "focus",
    }
    assert required <= COLORS.keys()


def test_popup_and_menu_states_have_explicit_contrast_rules():
    assert "QComboBox QAbstractItemView::item:selected" in APP_STYLE
    assert "QComboBox QAbstractItemView::item:hover" in APP_STYLE
    assert "QMenu::item:selected" in APP_STYLE
    assert "QMenu::item:disabled" in APP_STYLE
    assert f"color: {COLORS['text_selected']}" in APP_STYLE
    assert f"background: {COLORS['selection']}" in APP_STYLE
