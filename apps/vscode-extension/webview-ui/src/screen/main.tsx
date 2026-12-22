import React from "react";
import ReactDOM from "react-dom/client";
import { acquireVsCodeApiSingleton } from "../sharedVscodeApi";
import { installThemeSync } from "../theme";
import { ScreenApp } from "./ScreenApp";
import "../index.css";
import "../godmode/godmode.css";
import "./screen.css";

const api = acquireVsCodeApiSingleton();
installThemeSync(document, window, message => api.postMessage(message));
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode><ScreenApp send={message => api.postMessage(message)} /></React.StrictMode>);
