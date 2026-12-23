// Holds the widget the way a bottom panel does, without installing the whole Plasma desktop.
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.plasmoid

ContainmentItem {
    id: root

    property Item widget: null

    Rectangle {
        anchors.fill: parent
        color: Kirigami.Theme.backgroundColor
    }

    Item {
        id: slot
        x: 20
        // The widget reports its width only after it gets a place to draw.
        width: Math.max(height, root.widget ? root.widget.Layout.preferredWidth : 0)
        height: 44
    }

    Containment.onAppletAdded: function(applet, geometry) {
        const item = root.itemFor(applet)
        // The popup must stay open when the virtual screen moves the focus.
        item.hideOnWindowDeactivate = false
        item.parent = slot
        item.anchors.fill = slot
        item.visible = true
        root.widget = item
    }
}
