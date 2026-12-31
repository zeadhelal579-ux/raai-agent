// Mounts the local dashboard and loads the shared visual styles.
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

const root = document.getElementById("root");
if (!root) throw new Error("Dashboard root element is missing.");
createRoot(root).render(<App />);

