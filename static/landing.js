// The full graph closes on a click anywhere outside it, like a menu.
const graph = document.querySelector(".graph");
document.addEventListener("click", (e) => {
  if (graph.open && !graph.contains(e.target)) graph.open = false;
});
