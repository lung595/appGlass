import QtQuick
import qs.Common
import qs.Widgets

// Apps: every app of the last status with its status, route and switch
CategoryPage {
    id: page

    category: "apps"

    StyledText {
        width: parent.width
        visible: !page.view.filtering
        text: "Every route is on by default; Mod and Forced ones go live once their hidden check passes."
        color: Theme.surfaceVariantText
        font.pixelSize: Theme.fontSizeSmall
    }

    AppList {
        objectName: "appList"
        width: parent.width
        view: page.view
        host: page.host
    }
}
