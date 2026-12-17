:- encoding(utf8).
% main.pl - Punto de entrada único del sistema experto de Medicina MCP

:- consult('schema.pl').
:- consult('enfermedades.pl').
:- consult('catalogo.pl').
:- consult('inferencia.pl').
:- consult('recomendador.pl').
:- consult('api.pl').
