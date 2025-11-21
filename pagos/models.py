from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError

from clientes.models import Cliente
from pedidos.models import Pedido
from alquileres.models import Alquiler


class Pago(models.Model):
    """
    Modelo unificado para TODOS los movimientos de dinero.
    Incluye ingresos, egresos, garantías y los nuevos tipos generales.
    """

    # ----------- TIPOS DE PAGO -----------  
    TIPO_CHOICES = (
        # --- TIPOS OPERATIVOS NUEVOS ---
        ("ALQUILER", "Pago de Alquiler"),
        ("COMPRA_INSUMOS", "Compra de Insumos"),
        ("PAGO_TRABAJADORES", "Pago a Trabajadores"),
        ("SERVICIOS", "Servicios"),
        ("MANTENIMIENTO", "Mantenimiento"),
        ("OTRO_MOVIMIENTO", "Otro Movimiento"),

        # --- INGRESOS EXISTENTES ---
        ("SENIA", "Seña / Anticipo"),
        ("SALDO", "Saldo"),
        ("GARANTIA", "Garantía cobrada"),
        ("DEVOLUCION_TARDIA", "Cobro por devolución tardía"),
        ("OTRO_INGRESO", "Otro ingreso"),

        # --- EGRESOS EXISTENTES ---
        ("DEVOLUCION_GARANTIA", "Devolución garantía"),
        ("APLICACION_GARANTIA", "Garantía aplicada a daños"),
        ("OTRO_EGRESO", "Otro egreso"),
    )

    # ----------- MÉTODOS DE PAGO -----------  
    METODOS = (
        ("EFECTIVO", "Efectivo"),
        ("TRANSFERENCIA", "Transferencia"),
        ("TARJETA", "Tarjeta"),
    )

    # ----------- INGRESO / EGRESO -----------  
    SENTIDO_CHOICES = (
        ("INGRESO", "Ingreso"),
        ("EGRESO", "Egreso"),
    )

    # ----------- ESTADOS GARANTÍA -----------  
    GARANTIA_ESTADOS = (
        ("PENDIENTE", "Pendiente"),
        ("DEVUELTA", "Devuelta"),
        ("APLICADA", "Aplicada"),
    )

    # ----------- CAMPOS PRINCIPALES -----------  
    id_pago = models.AutoField(primary_key=True)
    fecha_pago = models.DateTimeField(default=timezone.now)

    pedido = models.ForeignKey(
        Pedido,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos"
    )

    alquiler = models.ForeignKey(
        Alquiler,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos"
    )

    cliente = models.ForeignKey(
        Cliente,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos"
    )

    tipo_pago = models.CharField(max_length=30, choices=TIPO_CHOICES)
    sentido = models.CharField(max_length=10, choices=SENTIDO_CHOICES, default="INGRESO")

    monto = models.DecimalField(max_digits=12, decimal_places=2)
    metodo_pago = models.CharField(max_length=20, choices=METODOS, blank=True)

    comprobante_pago = models.CharField(max_length=120, blank=True)
    notas = models.CharField(max_length=255, blank=True)

    estado_garantia = models.CharField(
        max_length=20,
        choices=GARANTIA_ESTADOS,
        null=True,
        blank=True
    )

    caja = models.ForeignKey(
        'caja.Caja',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos"
    )

    class Meta:
        ordering = ["-fecha_pago", "-id_pago"]
        verbose_name = "Pago"
        verbose_name_plural = "Pagos"

    def __str__(self):
        if self.pedido_id:
            origen = f"PED-{self.pedido_id}"
        elif self.alquiler_id:
            origen = f"ALQ-{self.alquiler_id}"
        else:
            origen = "Extraordinario"

        return f"Pago #{self.id_pago} {self.get_tipo_pago_display()} ${self.monto} ({origen})"

    # ----------- VALIDACIONES LIGERAS EN MODELO (no duplicamos reglas complejas) -----------  
    def clean(self):
        super().clean()

        # Tipos que requieren origen
        tipos_con_origen = [
            "SENIA", "SALDO", "GARANTIA",
            "DEVOLUCION_GARANTIA", "APLICACION_GARANTIA"
        ]
        if self.tipo_pago in tipos_con_origen:
            if not self.pedido and not self.alquiler:
                raise ValidationError(
                    f"El tipo '{self.get_tipo_pago_display()}' debe estar asociado a un Pedido o Alquiler."
                )
            if self.pedido and self.alquiler:
                raise ValidationError("No se puede asociar a Pedido y Alquiler al mismo tiempo.")

        # GARANTÍA → solo alquiler
        tipos_garantia = ["GARANTIA", "DEVOLUCION_GARANTIA", "APLICACION_GARANTIA"]
        if self.tipo_pago in tipos_garantia and not self.alquiler:
            raise ValidationError(
                f"El tipo '{self.get_tipo_pago_display()}' debe estar asociado a un Alquiler."
            )

        # Auto asignaciones leves: si tipo es garantía/ devolución/aplicación, set estado por defecto si no hay
        if self.tipo_pago == "GARANTIA" and not self.estado_garantia:
            self.estado_garantia = "PENDIENTE"
        if self.tipo_pago == "DEVOLUCION_GARANTIA":
            self.estado_garantia = "DEVUELTA"
        if self.tipo_pago == "APLICACION_GARANTIA":
            self.estado_garantia = "APLICADA"

    def save(self, *args, **kwargs):
        self.full_clean()

        # Auto cliente si no viene
        if not self.cliente:
            if self.pedido:
                self.cliente = getattr(self.pedido, "cliente", None) or getattr(self.pedido, "cliente_fk", None)
            elif self.alquiler:
                self.cliente = getattr(self.alquiler, "cliente_fk", None) or getattr(self.alquiler, "cliente", None)

        # Auto caja abierta si existe
        if not self.caja_id:
            try:
                from caja.models import Caja
                caja_abierta = Caja.objects.filter(estado="ABIERTA").first()
                if caja_abierta:
                    self.caja = caja_abierta
            except Exception:
                # si no existe app caja, ignoramos
                pass

        super().save(*args, **kwargs)
