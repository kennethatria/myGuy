const express = require('express');

// JSON bodies, with req.body always an object.  Express 5 leaves it
// undefined when a request carries no JSON body (Express 4 gave {}), and
// handlers destructure it: without this, such a request answers 500
// instead of the handler's 400.
module.exports = [
  express.json(),
  (req, _res, next) => {
    req.body ??= {};
    next();
  },
];
