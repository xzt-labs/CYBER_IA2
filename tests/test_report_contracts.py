import unittest

from report_contracts import validate_wifi_diagnostic_report


class WifiDiagnosticReportContractTests(unittest.TestCase):
    def test_accepts_complete_evidence_oriented_report(self):
        report = """# Diagnóstico de red Wi-Fi

## Hechos
La interfaz inalámbrica mantiene un enlace activo y la señal observada debe interpretarse según su RSSI en dBm. La información de conectividad procede de las herramientas locales ejecutadas.

## Hallazgos
La dirección IP local y las rutas disponibles permiten revisar el direccionamiento y el camino de salida. La configuración DNS informa qué resolvedores se han configurado, pero no demuestra por sí sola que la resolución funcione.

## Incertidumbres
No se ejecutaron pruebas de latencia, pérdida de paquetes ni resolución DNS activa. Por tanto, no se puede atribuir una degradación de Internet únicamente a estos datos.

## Recomendaciones
Realizar pruebas controladas de conectividad, comprobar el gateway y verificar la resolución de nombres. Comparar la señal y el enlace en distintos puntos antes de cambiar la configuración.
"""
        accepted, reason = validate_wifi_diagnostic_report(report, {}, {}, [])
        self.assertTrue(accepted)
        self.assertEqual(reason, "wifi_diagnostic_report_accepted")

    def test_rejects_tool_inventory_without_analysis(self):
        report = """# Informe
## Herramientas utilizadas
- wifi.scan
- wifi.interfaces
- wifi.current_link
- network.addresses
- network.routes
- network.dns
"""
        accepted, reason = validate_wifi_diagnostic_report(report, {}, {}, [])
        self.assertFalse(accepted)
        self.assertEqual(reason, "report_too_short")

    def test_rejects_report_missing_required_topic(self):
        report = """# Diagnóstico de red Wi-Fi
## Hechos
La interfaz mantiene enlace activo y la señal RSSI observada es estable según los datos disponibles. La conectividad se evaluó mediante información local.

## Hallazgos
La dirección IP local y las rutas disponibles permiten analizar el direccionamiento. No se obtuvo evidencia suficiente para concluir que existe un fallo.

## Incertidumbres
No se midió latencia ni pérdida de paquetes. Tampoco se comprobó el gateway con una prueba activa.

## Recomendaciones
Verificar conectividad y rutas con pruebas autorizadas. Comparar la señal en varios puntos para detectar variaciones.
"""
        accepted, reason = validate_wifi_diagnostic_report(report, {}, {}, [])
        self.assertFalse(accepted)
        self.assertEqual(reason, "missing_topic:dns")


if __name__ == "__main__":
    unittest.main()
