/// <reference types="vite/client" />

declare module "cytoscape-fcose" {
  import type cytoscape = require("cytoscape");
  const fcose: cytoscape.Ext;
  export = fcose;
}
