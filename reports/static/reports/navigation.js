const menuToggle = document.querySelector(".menu-toggle");
const sidebar = menuToggle.closest(".sidebar");
const menu = document.getElementById(menuToggle.getAttribute("aria-controls"));

function setMenuOpen(open) {
    menuToggle.setAttribute("aria-expanded", String(open));
    sidebar.dataset.menuOpen = String(open);
}

menuToggle.hidden = false;
setMenuOpen(false);

menuToggle.addEventListener("click", () => {
    setMenuOpen(menuToggle.getAttribute("aria-expanded") !== "true");
});

sidebar.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menuToggle.getClientRects().length && menuToggle.getAttribute("aria-expanded") === "true") {
        if (menu.contains(document.activeElement)) {
            menuToggle.focus();
        }
        setMenuOpen(false);
    }
});
