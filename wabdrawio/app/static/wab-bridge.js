/*
 * Pont WABdrawio <-> draw.io (injecté par le serveur local dans la page de draw.io).
 *
 * S'enregistre comme extension draw.io pour obtenir l'éditeur, puis expose
 * window.wabBridge à la page hôte (même origine, appels directs) :
 *   locate({page, ids})        affiche le folio, sélectionne les cellules et zoome dessus
 *   applyRoutes(page, routes)  pose les points de passage calculés par le routeur
 *   current()                  folio affiché
 * et prévient la page hôte (window.parent.wabHost.onCellsMoved) quand le
 * dessinateur déplace des éléments, pour relancer le routage des fils.
 */
(function () {
  'use strict';

  function setup(ui) {
    var graph = ui.editor.graph;
    var model = graph.getModel();

    function pageByName(name) {
      if (!ui.pages) return null;
      for (var i = 0; i < ui.pages.length; i++) {
        if (ui.pages[i].getName() === name) return ui.pages[i];
      }
      return null;
    }

    function showPage(name) {
      var page = pageByName(name);
      if (page != null && page !== ui.currentPage) ui.selectPage(page);
      return page;
    }

    function locate(spec) {
      if (spec.page) showPage(spec.page);
      var cells = [];
      (spec.ids || []).forEach(function (id) {
        var c = model.getCell(id);
        if (c != null) cells.push(c);
      });
      if (cells.length === 0) return false;
      graph.setSelectionCells(cells);
      var bounds = graph.getBoundingBox(cells);   // coordonnées écran, à l'échelle courante
      if (bounds != null) {
        var s = graph.view.scale;
        var cw = graph.container.clientWidth, ch = graph.container.clientHeight;
        // zoom pour que l'élément (plus une marge) remplisse la vue, borné à [20 %, 200 %]
        var target = Math.min(cw / (bounds.width / s + 200), ch / (bounds.height / s + 200));
        graph.zoomTo(Math.max(0.2, Math.min(2, target)));
        // centrage de la vue sur l'élément
        var b2 = graph.getBoundingBox(cells);
        if (b2 != null) {
          graph.container.scrollLeft = b2.x + b2.width / 2 - cw / 2;
          graph.container.scrollTop = b2.y + b2.height / 2 - ch / 2;
        }
      }
      return true;
    }

    function applyRoutes(pageName, routes) {
      // routes : {idArête: {points: [[x, y], ...], style: {clé: valeur}}}
      if (pageName && ui.currentPage && ui.currentPage.getName() !== pageName) return 0;
      var n = 0;
      model.beginUpdate();
      try {
        Object.keys(routes).forEach(function (id) {
          var edge = model.getCell(id);
          if (edge == null || !model.isEdge(edge)) return;
          var r = routes[id];
          var geo = edge.getGeometry();
          geo = geo != null ? geo.clone() : new mxGeometry();
          geo.points = r.points.map(function (p) { return new mxPoint(p[0], p[1]); });
          model.setGeometry(edge, geo);
          var style = model.getStyle(edge) || '';
          Object.keys(r.style || {}).forEach(function (k) {
            style = mxUtils.setStyle(style, k, r.style[k]);
          });
          model.setStyle(edge, style);
          n++;
        });
      } finally {
        model.endUpdate();
      }
      return n;
    }

    // déplacement d'éléments par le dessinateur -> la page hôte relance le routage
    var timer = null;
    graph.addListener(mxEvent.CELLS_MOVED, function (sender, evt) {
      var cells = evt.getProperty('cells') || [];
      var ids = cells.filter(function (c) { return !model.isEdge(c); }).map(function (c) { return c.id; });
      if (ids.length === 0) return;
      clearTimeout(timer);
      timer = setTimeout(function () {
        try {
          if (window.parent && window.parent.wabHost && window.parent.wabHost.onCellsMoved) {
            window.parent.wabHost.onCellsMoved(ui.currentPage ? ui.currentPage.getName() : null, ids);
          }
        } catch (e) { /* page hôte absente */ }
      }, 700);
    });

    window.wabBridge = {
      locate: locate,
      applyRoutes: applyRoutes,
      // XML du folio affiché (positions à jour, sans attendre la sauvegarde automatique)
      pageXml: function () { return mxUtils.getXml(ui.editor.getGraphXml()); },
      current: function () { return ui.currentPage ? ui.currentPage.getName() : null; }
    };
    try {
      if (window.parent && window.parent.wabHost && window.parent.wabHost.onBridgeReady) {
        window.parent.wabHost.onBridgeReady();
      }
    } catch (e) { /* page hôte absente */ }
  }

  // Enregistrement comme extension : avant la création de l'éditeur, App range les extensions
  // dans App.DrawPlugins et les appelle à l'initialisation ; après, Draw.loadPlugin les appelle
  // tout de suite. Dans les deux cas draw.io décrémente embedModePluginsCount : on l'incrémente
  // d'abord pour ne pas retarder ni dérégler le démarrage du mode intégré.
  var tries = 0;
  var poll = setInterval(function () {
    tries++;
    if (window.App && window.Draw && typeof window.Draw.loadPlugin === 'function') {
      clearInterval(poll);
      App.embedModePluginsCount = (App.embedModePluginsCount || 0) + 1;
      window.Draw.loadPlugin(setup);
    } else if (tries > 600) {
      clearInterval(poll);
    }
  }, 20);
})();
